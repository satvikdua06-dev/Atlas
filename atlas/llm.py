"""Client for a local OpenAI-compatible server (LM Studio on :1234, Ollama on :11434/v1).

Only standard-library HTTP; the base URL is checked to be on this machine in config.py.
"""
import hashlib
import json
import re
import urllib.error
import urllib.request


class LLMError(RuntimeError):
    pass


class LLM:
    def __init__(self, cfg, con=None):
        self.base = cfg["llm_base_url"].rstrip("/")
        self.embed_base = (cfg.get("embed_base_url") or cfg["llm_base_url"]).rstrip("/")
        self.chat_model = cfg["chat_model"]
        self.embed_model = cfg["embed_model"]
        self.con = con

    # -- transport -------------------------------------------------------
    def _req(self, method, path, body=None, timeout=120, base=None):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(
            (base or self.base) + path, data=data, method=method,
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "ignore")[:400]
            raise LLMError(f"{e.code} from local AI server: {detail}") from e
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            raise LLMError(f"Local AI server not reachable at {self.base}: {e}") from e

    def models(self):
        try:
            ids = [m["id"] for m in self._req("GET", "/models", timeout=4)["data"]]
        except Exception:
            ids = None
        if self.embed_base != self.base:          # the built-in engine: search runs in its own process
            try:
                ids = (ids or []) + [m["id"] for m in self._req("GET", "/models", timeout=4, base=self.embed_base)["data"]]
            except Exception:
                pass
        return ids

    def status(self):
        m = self.models()
        return {
            "online": m is not None,
            "chat": bool(m) and self.chat_model in m,
            "embed": bool(m) and self.embed_model in m,
            "chat_model": self.chat_model,
            "embed_model": self.embed_model,
        }

    # -- embeddings ------------------------------------------------------
    def _prefix(self, query):
        name = self.embed_model.lower()
        if "nomic" in name:
            return "search_query: " if query else "search_document: "
        if "qwen3-embedding" in name and query:
            return "Instruct: Given a search query, retrieve relevant passages from the user's files\nQuery: "
        return ""

    def embed(self, texts, query=False):
        pre = self._prefix(query)
        body = {"model": self.embed_model, "input": [pre + (t or " ")[:3000] for t in texts]}
        out = self._req("POST", "/embeddings", body, timeout=600, base=self.embed_base)
        data = sorted(out["data"], key=lambda d: d.get("index", 0))
        return [d["embedding"] for d in data]

    # -- chat ------------------------------------------------------------
    def chat(self, messages, max_tokens=800, temperature=0.2, schema=None, cache=True):
        body = {
            "model": self.chat_model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "stream": False,
        }
        if schema:
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "result", "strict": True, "schema": schema},
            }
        key = hashlib.sha1(json.dumps(body, sort_keys=True).encode("utf-8")).hexdigest()
        if cache and self.con is not None:
            r = self.con.execute("SELECT value FROM llm_cache WHERE key=?", (key,)).fetchone()
            if r:
                return r[0]
        try:
            out = self._req("POST", "/chat/completions", body, timeout=900)
        except LLMError:
            if not schema:
                raise
            body.pop("response_format")          # server without structured output support
            out = self._req("POST", "/chat/completions", body, timeout=900)
        txt = out["choices"][0]["message"].get("content") or ""
        txt = re.sub(r"<think>.*?</think>", "", txt, flags=re.S).strip()
        if cache and self.con is not None:
            self.con.execute("INSERT OR REPLACE INTO llm_cache(key, value) VALUES(?, ?)", (key, txt))
            self.con.commit()
        return txt

    def chat_stream(self, messages, max_tokens=400, temperature=0.2):
        """Yield answer text pieces as the local model writes them (OpenAI-style SSE)."""
        body = {"model": self.chat_model, "messages": messages, "max_tokens": max_tokens,
                "temperature": temperature, "stream": True}
        req = urllib.request.Request(self.base + "/chat/completions", data=json.dumps(body).encode("utf-8"),
                                     method="POST", headers={"Content-Type": "application/json"})
        in_think = False
        try:
            with urllib.request.urlopen(req, timeout=900) as r:
                for raw in r:
                    line = raw.decode("utf-8", "ignore").strip()
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        delta = json.loads(data)["choices"][0].get("delta", {}).get("content") or ""
                    except (json.JSONDecodeError, KeyError, IndexError):
                        continue
                    if "<think>" in delta:
                        in_think = True
                    if in_think:
                        if "</think>" in delta:
                            in_think = False
                            delta = delta.split("</think>", 1)[1]
                        else:
                            continue
                    if delta:
                        yield delta
        except urllib.error.HTTPError as e:
            raise LLMError(f"{e.code} from local AI server: {e.read().decode('utf-8', 'ignore')[:400]}") from e
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            raise LLMError(f"Local AI server not reachable at {self.base}: {e}") from e

    def chat_json(self, messages, schema, max_tokens=1500):
        txt = self.chat(messages, max_tokens=max_tokens, temperature=0.0, schema=schema)
        try:
            return json.loads(txt)
        except json.JSONDecodeError:
            m = re.search(r"\{.*\}", txt, flags=re.S)
            if m:
                try:
                    return json.loads(m.group(0))
                except json.JSONDecodeError:
                    pass
        return None
