"""Several people asking at once: engine slots, the setting, and the 'waiting' message."""
import json
import threading

import pytest

from atlas import config, localai


def _cfg(tmp_path, monkeypatch, **extra):
    monkeypatch.setattr(config, "BASE", tmp_path)
    monkeypatch.setattr(config, "DATA", tmp_path)
    (tmp_path / "config.local.json").write_text(json.dumps({"ai_backend": "builtin", **extra}))
    return config.load()


def _val(args, flag):
    return args[args.index(flag) + 1]


def test_personal_atlas_answers_one_at_a_time(tmp_path, monkeypatch):
    cfg = _cfg(tmp_path, monkeypatch)
    assert cfg["parallel_answers"] == 1
    a = localai.args_for(cfg, "chat")
    assert _val(a, "-np") == "1" and "--kv-unified" not in a
    assert _val(localai.args_for(cfg, "embed"), "-np") == "1"


def test_several_answers_share_one_engine(tmp_path, monkeypatch):
    cfg = _cfg(tmp_path, monkeypatch, parallel_answers=4)
    a = localai.args_for(cfg, "chat")
    # one slot per person plus one for Atlas's own sorting, all drawing on one shared memory pool
    assert _val(a, "-np") == "5" and "--kv-unified" in a
    assert int(_val(a, "-c")) >= 8192 + 4 * 2048
    assert a.count("-m") == 1                              # still one copy of the model
    e = localai.args_for(cfg, "embed")
    assert _val(e, "-np") == "2" and int(_val(e, "-c")) == 4096


def test_shared_profile_defaults_to_four(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "BASE", tmp_path)
    monkeypatch.setattr(config, "DATA", tmp_path)
    monkeypatch.setattr(config, "SHARED", True)
    assert config.load()["parallel_answers"] == 4


def test_setting_must_be_one_to_eight(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "BASE", tmp_path)
    monkeypatch.setattr(config, "DATA", tmp_path)
    assert config.save_settings({"parallel_answers": 8})["parallel_answers"] == 8
    for bad in (0, 9, "four"):
        with pytest.raises(ValueError):
            config.save_settings({"parallel_answers": bad})
    assert config.LABELS["parallel_answers"] == "Questions answered at once"


class SlowLLM:
    """Answers only when told to, so a test can hold one question open."""
    def __init__(self):
        self.go = threading.Event()
        self.started = threading.Event()

    def chat_stream(self, msgs, max_tokens=400, temperature=0.2):
        self.started.set()
        self.go.wait(5)
        yield "done"


def _engine(tmp_path, n):
    from atlas.engine import Engine
    cfg = {**config.DEFAULTS, "db_path": str(tmp_path / "a.db"), "root": str(tmp_path), "parallel_answers": n}
    eng = Engine(cfg)
    eng.llm = SlowLLM()
    eng._prepare_ask = lambda q, allowed=None: ({"results": [], "semantic": False}, [{"role": "user", "content": q}], None)
    eng._finish = lambda found, a: None
    return eng


def test_extra_question_is_told_it_is_waiting(tmp_path):
    eng = _engine(tmp_path, 1)
    first = []
    t = threading.Thread(target=lambda: first.extend(eng.ask_stream("one")))
    t.start()
    assert eng.llm.started.wait(5)
    second = eng.ask_stream("two")
    assert next(second)["type"] == "results"
    assert next(second) == {"type": "waiting"}           # the only spot is taken
    eng.llm.go.set()
    rest = list(second)
    t.join(5)
    assert [e["type"] for e in rest] == ["delta", "done"]
    assert "waiting" not in [e["type"] for e in first]


def test_questions_within_the_limit_dont_wait(tmp_path):
    eng = _engine(tmp_path, 2)
    t = threading.Thread(target=lambda: list(eng.ask_stream("one")))
    t.start()
    assert eng.llm.started.wait(5)
    second = eng.ask_stream("two")
    next(second)
    eng.llm.go.set()
    assert next(second)["type"] == "delta"                # straight to the answer, no waiting
    list(second)
    t.join(5)


def test_spot_is_freed_when_the_reader_leaves(tmp_path):
    eng = _engine(tmp_path, 1)
    eng.llm.go.set()
    s = eng.ask_stream("one")
    next(s), next(s)                                       # results, first piece of the answer
    s.close()                                              # the person closed the page mid-answer
    again = eng.ask_stream("two")
    next(again)
    assert next(again)["type"] == "delta"
