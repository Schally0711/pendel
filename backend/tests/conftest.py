import pytest
from fastapi.testclient import TestClient

from pendel.setup import setup_code

PASSWORD = "correct horse battery"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("PENDEL_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("PENDEL_SECURE_COOKIES", "false")
    from pendel import auth, oidc
    from pendel.config import get_settings
    from pendel.db import get_engine, get_sessionmaker

    get_settings.cache_clear()
    get_engine.cache_clear()
    get_sessionmaker.cache_clear()
    from pendel import setup

    setup.reset()
    for limiter in vars(auth).values():
        if isinstance(limiter, auth.RateLimiter):
            limiter._hits.clear()
    oidc.reset()
    from pendel.main import create_app

    with TestClient(create_app(), headers={"X-Requested-With": "pendel"}) as c:
        yield c


@pytest.fixture
def admin(client):
    """Client logged in as the first (admin) user."""
    r = client.post(
        "/api/setup",
        json={
            "email": "Admin@Example.org",
            "password": PASSWORD,
            "display_name": "Admin",
            "setup_code": setup_code(),
        },
    )
    assert r.status_code == 201, r.text
    return client


@pytest.fixture
def configure(client, monkeypatch):
    """Change PENDEL_* settings of the running app: configure(SMTP_HOST="x", ...)."""
    from pendel.config import get_settings

    def change(**env: str) -> None:
        for key, value in env.items():
            monkeypatch.setenv(f"PENDEL_{key}", value)
        get_settings.cache_clear()

    yield change
    get_settings.cache_clear()


@pytest.fixture
def outbox(configure, monkeypatch):
    """Turn e-mail on and collect the messages instead of sending them."""
    from pendel import mail

    sent = []
    configure(SMTP_HOST="smtp.test", SMTP_FROM="Pendel <pendel@example.org>")
    configure(PUBLIC_URL="https://pendel.example.org")
    monkeypatch.setattr(mail, "_deliver", lambda msg, to: sent.append((to, msg)))
    return sent
