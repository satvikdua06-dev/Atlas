import json
import sys

from atlas import config, localai, modelstore


def test_dev_checkout_defaults_to_lm_studio(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "BASE", tmp_path)
    monkeypatch.setattr(config, "DATA", tmp_path)
    cfg = config.load()
    assert cfg["ai_backend"] == "lmstudio" and cfg["llm_base_url"] == "http://127.0.0.1:1234/v1"


def test_installed_app_uses_its_own_folders_and_engine(tmp_path, monkeypatch):
    res, data = tmp_path / "app", tmp_path / "LocalAppData" / "FileAtlas"
    res.mkdir()
    monkeypatch.setattr(config, "FROZEN", True)
    monkeypatch.setattr(config, "BASE", res)
    monkeypatch.setattr(config, "DATA", data)
    cfg = config.load()
    assert cfg["ai_backend"] == "builtin" and cfg["port"] == 8770
    assert cfg["db_path"] == str(data / "data" / "atlas.db")
    assert config.settings_path() == data / "settings.json"
    assert cfg["model_paths"]["chat"] == str(data / "models" / "Qwen2.5-3B-Instruct-Q4_K_M.gguf")
    assert cfg["chat_model"] == "qwen2.5-3b-instruct" and cfg["vision_model"] == "gemma-3-4b-it"
    assert cfg["whisper_model"] == str(data / "models" / "ggml-base.bin")
    assert cfg["llama_server"] == str(res / "tools" / "llama" / "llama-server.exe")
    assert cfg["llm_base_url"] == f"http://127.0.0.1:{cfg['chat_port']}/v1"
    assert cfg["embed_base_url"] == f"http://127.0.0.1:{cfg['embed_port']}/v1" and cfg["chat_port"] != cfg["embed_port"]


def test_best_set_and_engine_args(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "BASE", tmp_path)
    monkeypatch.setattr(config, "DATA", tmp_path)
    (tmp_path / "config.local.json").write_text(json.dumps({"ai_backend": "builtin", "model_set": "best"}))
    cfg = config.load()
    assert cfg["chat_model"] == "qwen2.5-7b-instruct"
    a = localai.args_for(cfg, "embed")
    assert "--embeddings" in a and a[a.index("-m") + 1].endswith("nomic-embed-text-v1.5.Q8_0.gguf")
    v = localai.args_for(cfg, "vision")
    assert v[v.index("--mmproj") + 1].endswith("gemma-3-12b-mmproj-f16.gguf")
    assert v[v.index("--port") + 1] == str(cfg["chat_port"]) and "127.0.0.1" in v


def test_settings_accept_backend_and_set(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "BASE", tmp_path)
    monkeypatch.setattr(config, "DATA", tmp_path)
    cfg = config.save_settings({"ai_backend": "builtin", "model_set": "best"})
    assert cfg["model_set"] == "best"
    import pytest
    with pytest.raises(ValueError):
        config.save_settings({"model_set": "huge"})
