import importlib.util
from pathlib import Path


def _load_module():
    root = Path(__file__).resolve().parents[1]
    path = root / "youtube_auth.py"
    spec = importlib.util.spec_from_file_location("youtube_auth", path)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


def test_build_client_config_shape():
    mod = _load_module()
    cfg = mod.build_client_config("cid-123", "csecret-456")
    assert cfg["installed"]["client_id"] == "cid-123"
    assert cfg["installed"]["client_secret"] == "csecret-456"
    assert cfg["installed"]["token_uri"] == "https://oauth2.googleapis.com/token"
    assert "http://localhost" in cfg["installed"]["redirect_uris"]


def test_scopes_include_youtube_upload():
    mod = _load_module()
    assert "https://www.googleapis.com/auth/youtube.upload" in mod.SCOPES


def test_main_requires_client_credentials(monkeypatch, capsys):
    mod = _load_module()
    monkeypatch.delenv("YT_CLIENT_ID", raising=False)
    monkeypatch.delenv("YT_CLIENT_SECRET", raising=False)
    # simulate empty prompts
    monkeypatch.setattr("builtins.input", lambda *_a, **_k: "")
    rc = mod.main(["--channel", "itphonk"])
    assert rc == 2
    err = capsys.readouterr().err
    assert "YT_CLIENT_ID" in err
