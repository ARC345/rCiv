import importlib


def test_defaults(monkeypatch):
    monkeypatch.delenv("CIV_POSTGRES_DSN", raising=False)
    monkeypatch.delenv("PLATFORM_URL", raising=False)
    import civilization.config as cfg

    importlib.reload(cfg)
    assert cfg.PLATFORM_URL == "http://localhost:8000"
    assert "rciv_civ" in cfg.CIV_POSTGRES_DSN
