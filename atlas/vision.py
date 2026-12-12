"""Talking to the local vision model (Gemma 4 in LM Studio) and swapping it in for the chat model.

The 8 GB GPU cannot hold Gemma and the chat model together: jobs that need vision unload the chat model, use
Gemma, then restore the chat model (search keeps working; Ask AI pauses meanwhile).
"""
import base64
import json
import re
import urllib.request

from .models import _run, ensure_loaded, find_lms


class VisionError(RuntimeError):
    pass


def ask_image(cfg, jpeg, prompt, max_tokens):
    body = {"model": cfg["vision_model"], "temperature": 0, "max_tokens": max_tokens, "repeat_penalty": 1.15,
            "reasoning_effort": "none",
            "messages": [{"role": "user", "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(jpeg).decode()}}]}]}
    req = urllib.request.Request(cfg["llm_base_url"].rstrip("/") + "/chat/completions",
                                 data=json.dumps(body).encode("utf-8"), headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=600) as r:
            out = json.loads(r.read().decode("utf-8"))
    except Exception as e:  # noqa: BLE001
        raise VisionError(str(e)) from e
    txt = out["choices"][0]["message"].get("content") or ""
    return re.sub(r"<think>.*?</think>", "", txt, flags=re.S).strip()


def swap_to_vision(cfg, log):
    if cfg.get("ai_backend") == "builtin":
        from . import localai
        if not localai.to_vision(cfg, log):
            raise VisionError("the image model could not be started")
        return
    lms = find_lms()
    if not lms:
        raise VisionError("LM Studio CLI not found")
    _, ps = _run([lms, "ps"], timeout=30)
    if cfg["chat_model"] in ps and cfg["chat_model"] != cfg["vision_model"]:
        log(f"Unloading {cfg['chat_model']} to make room for {cfg['vision_model']} (Ask AI paused while reading)")
        _run([lms, "unload", cfg["chat_model"]], timeout=120)
    if cfg["vision_model"] not in ps:
        log(f"Loading {cfg['vision_model']}...")
        code, out = _run([lms, "load", cfg["vision_model"], "--gpu", "max", "-c", "4096", "-y"], timeout=600)
        if code != 0:
            raise VisionError(f"could not load {cfg['vision_model']}: {out.strip()[-300:]}")


def swap_back(cfg, log):
    if cfg.get("ai_backend") == "builtin":
        from . import localai
        localai.back_to_chat(cfg, log)
        return
    lms = find_lms()
    if lms and cfg["chat_model"] != cfg["vision_model"]:
        _run([lms, "unload", cfg["vision_model"]], timeout=120)
    ensure_loaded(cfg, log)
    log("Chat model restored - Ask AI available again")
