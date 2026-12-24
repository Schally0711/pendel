import re

from fastapi.testclient import TestClient

from .conftest import PASSWORD

NEW = {"email": "new@example.org", "password": PASSWORD, "display_name": "New <b>"}


def _fresh(client) -> TestClient:
    return TestClient(client.app, headers={"X-Requested-With": "pendel"})


def _text(msg) -> str:
    return msg.get_body(("plain",)).get_content()


def _token(msg, page: str) -> str:
    return re.search(rf"https://pendel\.example\.org/{page}/(\S+)", _text(msg)).group(1)


def _login(c, email=NEW["email"], password=PASSWORD):
    return c.post("/api/auth/login", json={"email": email, "password": password})


def _open(admin):
    r = admin.put("/api/admin/instance", json={"registration_open": True})
    assert r.json()["registration_open"] is True


def test_closed_by_default_and_before_setup(client):
    assert client.post("/api/register", json=NEW).status_code == 403


def test_register_approve_without_mail(admin):
    guest = _fresh(admin)
    assert guest.post("/api/register", json=NEW).json()["detail"] == "registration_closed"
    _open(admin)
    assert guest.get("/api/auth/options").json() == {
        "password": True,
        "sso": None,
        "registration": True,
        "password_reset": False,
    }
    assert guest.post("/api/register", json=NEW).status_code == 202
    assert "set-cookie" not in guest.post("/api/register", json=NEW).headers  # known address: same answer

    # neither the login nor the token exchange works before the approval
    assert (_login(guest).status_code, _login(guest).json()["detail"]) == (403, "account_pending")
    assert _login(guest, password="wrong password").json()["detail"] == "invalid_credentials"
    r = guest.post("/api/auth/token", json={"email": NEW["email"], "password": PASSWORD, "name": "x"})
    assert r.status_code == 403

    pending = [u for u in admin.get("/api/admin/users").json() if u["pending"]]
    assert len(pending) == 1
    uid = pending[0]["id"]
    assert admin.patch(f"/api/admin/users/{uid}", json={"is_admin": True}).status_code == 409
    assert guest.post(f"/api/admin/users/{uid}/approve").status_code == 401
    assert admin.post(f"/api/admin/users/{uid}/approve").json()["pending"] is False
    assert _login(guest).status_code == 200
    assert guest.post(f"/api/admin/users/{uid}/approve").status_code == 403  # not an admin


def test_register_with_mail(admin, outbox):
    _open(admin)
    guest = _fresh(admin)
    guest.post("/api/register", json=NEW)
    assert [to for to, _ in outbox] == [NEW["email"]]  # admins only hear about confirmed addresses
    assert "&lt;b&gt;" in outbox[0][1].get_body(("html",)).get_content()
    user = admin.get("/api/admin/users").json()[1]
    assert (user["pending"], user["email_confirmed"]) == (True, False)

    guest.post("/api/register", json=NEW)  # again: a new link, the old one is void
    old, new = _token(outbox[0][1], "confirm"), _token(outbox[1][1], "confirm")
    assert guest.post(f"/api/register/confirm/{old}").status_code == 404
    assert guest.post(f"/api/register/confirm/{new}").status_code == 204
    assert guest.post(f"/api/register/confirm/{new}").status_code == 404
    assert outbox[-1][0] == "admin@example.org" and "https://pendel.example.org/admin" in _text(outbox[-1][1])

    admin.post(f"/api/admin/users/{user['id']}/approve")
    assert outbox[-1][0] == NEW["email"]
    count = len(outbox)
    guest.post("/api/register", json=NEW | {"password": "attacker password"})
    assert len(outbox) == count + 1 and "/login" in _text(outbox[-1][1])
    assert _login(guest).status_code == 200  # the password did not change


def test_registration_limits(admin, monkeypatch):
    from pendel import registration

    _open(admin)
    guest = _fresh(admin)
    monkeypatch.setattr(registration, "MAX_PENDING", 1)
    assert guest.post("/api/register", json=NEW).status_code == 202
    r = guest.post("/api/register", json=NEW | {"email": "b@example.org"})
    assert (r.status_code, r.json()["detail"]) == (429, "registration_full")
    for _ in range(3):
        guest.post("/api/register", json=NEW)
    assert guest.post("/api/register", json=NEW).json()["detail"] == "too_many_attempts"


def test_invitation_beats_pending_registration(admin, outbox):
    _open(admin)
    guest = _fresh(admin)
    guest.post("/api/register", json=NEW | {"password": "attacker password"})
    r = admin.post("/api/admin/invitations", json={"email": NEW["email"]}).json()
    assert r["emailed"] is True and _token(outbox[-1][1], "invite") == r["token"]
    assert guest.post(f"/api/invitations/{r['token']}/accept", json=NEW).status_code == 201
    assert _login(_fresh(admin)).status_code == 200
    assert _login(_fresh(admin), password="attacker password").status_code == 401


def test_unconfirmed_registrations_expire(admin, outbox):
    from datetime import timedelta

    from sqlalchemy import select

    from pendel import jobs
    from pendel.db import get_sessionmaker
    from pendel.models import User, utcnow

    _open(admin)
    _fresh(admin).post("/api/register", json=NEW)
    with get_sessionmaker()() as db:
        jobs.drop_unconfirmed(db)
        user = db.scalar(select(User).where(User.pending))
        user.created_at = utcnow() - timedelta(days=8)
        db.commit()
        jobs.drop_unconfirmed(db)
    assert len(admin.get("/api/admin/users").json()) == 1


def test_forgot_password(admin, outbox):
    guest = _fresh(admin)
    assert guest.post("/api/password-reset", json={"email": "nobody@example.org"}).status_code == 202
    assert outbox == []
    assert guest.post("/api/password-reset", json={"email": "ADMIN@example.org"}).status_code == 202
    token = _token(outbox[0][1], "reset")
    assert (
        guest.post(f"/api/password-reset/{token}", json={"new_password": "brand new pass"}).status_code == 204
    )
    assert _login(guest, "admin@example.org", "brand new pass").status_code == 200


def test_forgot_password_ignores_forged_host(admin, outbox):
    _fresh(admin).post(
        "/api/password-reset", json={"email": "admin@example.org"}, headers={"Host": "evil.test"}
    )
    assert "evil.test" not in outbox[0][1].as_string()


def test_forgot_password_needs_mail(admin):
    assert admin.post("/api/password-reset", json={"email": "admin@example.org"}).status_code == 404


def test_test_mail_reports_errors(admin, outbox, monkeypatch):
    from pendel import mail

    assert admin.post("/api/admin/mail/test").json() == {"ok": True, "to": "admin@example.org", "error": None}

    def refuse(msg, to):
        raise ConnectionRefusedError("nobody listens")

    monkeypatch.setattr(mail, "_deliver", refuse)
    r = admin.post("/api/admin/mail/test").json()
    assert not r["ok"] and "nobody listens" in r["error"]


def test_mail_header_injection_is_refused(admin, outbox):
    from pendel import mail

    assert mail.try_send("a@example.org\r\nBcc: b@example.org", mail.test_mail("de")) is False
    assert outbox == []
