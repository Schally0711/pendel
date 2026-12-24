import base64
import hashlib
import time
from urllib.parse import parse_qs, urlsplit

import httpx2 as httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from .conftest import PASSWORD

ISSUER = "https://idp.test/app/"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


class FakeProvider:
    """Minimal OpenID provider: issues whatever claims the test wants."""

    def __init__(self) -> None:
        self.person = {"sub": "alice-1", "email": "alice@example.org", "name": "Alice", "groups": ["staff"]}
        self.override: dict = {}  # changes to the ID token
        self.userinfo: dict | None = None
        self.key, self.algorithm = KEY, "RS256"
        self.codes: dict[str, dict] = {}

    def authorize(self, url: str) -> str:
        """Log in at the provider; returns the callback path with query."""
        q = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        assert q["code_challenge_method"] == "S256" and q["response_type"] == "code"
        code = f"code-{len(self.codes)}"
        self.codes[code] = q
        target = urlsplit(q["redirect_uri"])
        return f"{target.path}?code={code}&state={q['state']}"

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/app/.well-known/openid-configuration":
            return httpx.Response(
                200,
                json={
                    "issuer": ISSUER,
                    "authorization_endpoint": "https://idp.test/authorize",
                    "token_endpoint": "https://idp.test/token",
                    "jwks_uri": "https://idp.test/jwks",
                    "userinfo_endpoint": "https://idp.test/userinfo",
                },
            )
        if path == "/jwks":
            jwk = jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key(), as_dict=True)
            return httpx.Response(200, json={"keys": [jwk | {"kid": "k1", "use": "sig", "alg": "RS256"}]})
        if path == "/userinfo":
            return httpx.Response(200, json=self.userinfo or self.person)
        assert path == "/token"
        assert request.headers["authorization"] == httpx.BasicAuth("pendel", "s3cret")._auth_header
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        q = self.codes.pop(form["code"], None)
        verifier = hashlib.sha256(form["code_verifier"].encode()).digest()
        assert q and base64.urlsafe_b64encode(verifier).rstrip(b"=").decode() == q["code_challenge"]
        assert form["redirect_uri"] == q["redirect_uri"]
        now = int(time.time())
        claims = {"iss": ISSUER, "aud": "pendel", "iat": now, "exp": now + 300, "nonce": q["nonce"]}
        claims |= {"auth_time": now} | self.person | self.override
        token = jwt.encode(claims, self.key, algorithm=self.algorithm, headers={"kid": "k1"})
        return httpx.Response(200, json={"id_token": token, "access_token": "at", "token_type": "Bearer"})


@pytest.fixture
def idp(configure, monkeypatch):
    from pendel import oidc

    provider = FakeProvider()
    monkeypatch.setattr(
        oidc, "http_client", lambda: httpx.Client(transport=httpx.MockTransport(provider.handle))
    )
    configure(OIDC_ISSUER=ISSUER, OIDC_CLIENT_ID="pendel", OIDC_CLIENT_SECRET="s3cret", OIDC_NAME="Test-IdP")
    return provider


def _fresh(client) -> TestClient:
    return TestClient(client.app, headers={"X-Requested-With": "pendel"})


def _start(c, **body) -> str:
    r = c.post("/api/auth/oidc/start", json=body)
    assert r.status_code == 200, r.text
    return r.json()["url"]


def _sso(c, idp, **body) -> str:
    """Whole login; returns where the browser ends up."""
    r = c.get(idp.authorize(_start(c, **body)), follow_redirects=False)
    assert r.status_code == 303
    return r.headers["location"]


def _link(admin, idp) -> None:
    assert _sso(admin, idp, mode="link", password=PASSWORD) == "/account?sso=linked"


def test_off_by_default(admin):
    assert admin.get("/api/auth/options").json()["sso"] is None
    assert admin.post("/api/auth/oidc/start", json={}).status_code == 404


def test_link_and_login(admin, idp):
    assert admin.get("/api/auth/options").json()["sso"] == "Test-IdP"
    guest = _fresh(admin)
    assert _sso(guest, idp) == "/login?sso_error=sso_no_account"
    r = admin.post("/api/auth/oidc/start", json={"mode": "link", "password": "wrong"})
    assert r.json()["detail"] == "wrong_password"
    _link(admin, idp)
    assert _sso(guest, idp) == "/"
    assert guest.get("/api/me").json()["email"] == "admin@example.org"  # own account, not the claim's

    (identity,) = admin.get("/api/me/identities").json()
    assert identity["label"] == "alice@example.org"
    assert admin.delete(f"/api/me/identities/{identity['id']}").status_code == 204
    assert _sso(_fresh(admin), idp) == "/login?sso_error=sso_no_account"


def test_same_email_never_takes_over_an_account(admin, idp, configure):
    configure(OIDC_AUTO_PROVISION="true")
    idp.person["email"] = "Admin@example.org"
    guest = _fresh(admin)
    assert _sso(guest, idp) == "/login?sso_error=sso_email_taken"
    assert guest.get("/api/me").status_code == 401


def test_invitation(admin, idp):
    token = admin.post("/api/admin/invitations", json={}).json()["token"]
    guest = _fresh(admin)
    r = guest.post("/api/auth/oidc/start", json={"mode": "invite", "invitation": "nope"})
    assert r.status_code == 404
    assert _sso(guest, idp, mode="invite", invitation=token, locale="en") == "/settings"
    me = guest.get("/api/me").json()
    assert (me["email"], me["display_name"], me["locale"]) == ("alice@example.org", "Alice", "en")
    assert me["has_password"] is False
    idp.person |= {"sub": "bob", "email": "bob@example.org"}
    r = _fresh(admin).post("/api/auth/oidc/start", json={"mode": "invite", "invitation": token})
    assert r.status_code == 404  # used


def test_auto_provision_and_groups(admin, idp, configure):
    configure(OIDC_AUTO_PROVISION="true", OIDC_ALLOWED_GROUP="staff", OIDC_ADMIN_GROUP="bosses")
    guest = _fresh(admin)
    idp.person["groups"] = []
    assert _sso(guest, idp) == "/login?sso_error=sso_not_allowed"
    idp.person["groups"] = ["staff", "bosses"]
    assert _sso(guest, idp) == "/settings"
    assert guest.get("/api/me").json()["is_admin"] is True
    idp.person["groups"] = ["staff"]
    assert _sso(guest, idp) == "/"
    assert guest.get("/api/me").json()["is_admin"] is False


def test_last_admin_keeps_rights(admin, idp, configure):
    _link(admin, idp)
    configure(OIDC_ADMIN_GROUP="bosses")
    assert _sso(admin, idp) == "/"
    assert admin.get("/api/me").json()["is_admin"] is True


def test_open_registration_waits_for_approval(admin, idp):
    admin.put("/api/admin/instance", json={"registration_open": True})
    guest = _fresh(admin)
    assert _sso(guest, idp) == "/login?pending=1"
    assert guest.get("/api/me").status_code == 401
    uid = next(u["id"] for u in admin.get("/api/admin/users").json() if u["pending"])
    assert _sso(guest, idp) == "/login?pending=1"
    admin.post(f"/api/admin/users/{uid}/approve")
    assert _sso(guest, idp) == "/"


@pytest.mark.parametrize(
    "override",
    [
        {"nonce": "other"},
        {"aud": "someone-else"},
        {"iss": "https://evil.test/"},
        {"exp": 1},
        {"azp": "someone-else"},
    ],
)
def test_bad_tokens(admin, idp, override):
    _link(admin, idp)
    idp.override = override
    guest = _fresh(admin)
    assert _sso(guest, idp) == "/login?sso_error=sso_failed"
    assert guest.get("/api/me").status_code == 401


def test_bad_signatures(admin, idp):
    _link(admin, idp)
    idp.key = OTHER_KEY
    assert _sso(_fresh(admin), idp) == "/login?sso_error=sso_failed"
    idp.key, idp.algorithm = "s3cret" * 8, "HS256"  # signed with the shared secret
    assert _sso(_fresh(admin), idp) == "/login?sso_error=sso_failed"
    idp.key, idp.algorithm = None, "none"
    assert _sso(_fresh(admin), idp) == "/login?sso_error=sso_failed"


def test_userinfo_must_match(admin, idp, configure):
    configure(OIDC_AUTO_PROVISION="true")
    full, idp.person = idp.person, {"sub": "alice-1"}
    idp.userinfo = full | {"sub": "mallory"}
    assert _sso(_fresh(admin), idp) == "/login?sso_error=sso_failed"
    idp.userinfo = full
    guest = _fresh(admin)
    assert _sso(guest, idp) == "/settings"
    assert guest.get("/api/me").json()["display_name"] == "Alice"


def test_state_is_bound_to_browser_and_single_use(admin, idp):
    _link(admin, idp)
    guest, victim = _fresh(admin), _fresh(admin)
    callback = idp.authorize(_start(guest))
    # the attacker's callback URL opened in someone else's browser
    r = victim.get(callback, follow_redirects=False)
    assert r.headers["location"] == "/login?sso_error=sso_expired"
    _start(guest)
    r = guest.get(callback, follow_redirects=False)  # belongs to the previous flow
    assert r.headers["location"] == "/login?sso_error=sso_expired"
    callback = idp.authorize(_start(guest))
    assert guest.get(callback, follow_redirects=False).headers["location"] == "/"
    assert guest.get(callback, follow_redirects=False).headers["location"].endswith("sso_expired")


def test_identity_belongs_to_one_account(admin, idp, configure):
    configure(OIDC_AUTO_PROVISION="true")
    _sso(_fresh(admin), idp)
    assert _sso(admin, idp, mode="link", password=PASSWORD) == "/account?sso_error=sso_identity_taken"


def test_account_without_password(admin, idp, configure, outbox):
    from datetime import timedelta

    from pendel.db import get_sessionmaker
    from pendel.models import LoginSession, utcnow

    configure(OIDC_AUTO_PROVISION="true")
    guest = _fresh(admin)
    _sso(guest, idp)
    login = {"email": "alice@example.org", "password": ""}
    assert _fresh(admin).post("/api/auth/login", json=login).status_code == 401
    guest.post("/api/password-reset", json={"email": "alice@example.org"})
    assert outbox == []  # the mailbox is no way around the provider
    (identity,) = guest.get("/api/me/identities").json()
    assert guest.delete(f"/api/me/identities/{identity['id']}").json()["detail"] == "last_login_method"
    assert guest.post("/api/me/totp/setup", json={}).json()["detail"] == "password_needed"

    with get_sessionmaker()() as db:  # an older login is not enough for sensitive actions
        for s in db.query(LoginSession):
            s.created_at = utcnow() - timedelta(hours=1)
        db.commit()
    assert guest.post("/api/me/delete", json={}).json()["detail"] == "reauth_required"
    new = {"new_password": "a password at last"}
    assert guest.post("/api/me/password", json=new).json()["detail"] == "reauth_required"
    url = _start(guest, mode="reauth")
    assert "prompt=login" in url
    r = guest.get(idp.authorize(url), follow_redirects=False)
    assert r.headers["location"] == "/account?sso=confirmed"
    assert guest.post("/api/me/password", json=new).status_code == 204
    assert guest.post("/api/me/password", json=new).json()["detail"] == "wrong_password"
    assert guest.delete(f"/api/me/identities/{identity['id']}").status_code == 204


def test_reauth_needs_the_same_person(admin, idp, configure):
    configure(OIDC_AUTO_PROVISION="true")
    guest = _fresh(admin)
    _sso(guest, idp)
    idp.person = idp.person | {"sub": "bob", "email": "bob@example.org"}
    assert _sso(guest, idp, mode="reauth") == "/account?sso_error=sso_wrong_account"


def test_password_login_can_be_turned_off(admin, idp, configure):
    _link(admin, idp)
    configure(PASSWORD_LOGIN="false")
    guest = _fresh(admin)
    body = {"email": "admin@example.org", "password": PASSWORD}
    assert guest.post("/api/auth/login", json=body).json()["detail"] == "password_login_disabled"
    assert guest.post("/api/auth/token", json=body | {"name": "x"}).status_code == 403
    options = guest.get("/api/auth/options").json()
    assert (options["password"], options["registration"], options["password_reset"]) == (False, False, False)
    assert _sso(guest, idp) == "/"
    configure(OIDC_ISSUER="")  # without SSO nobody may be locked out
    assert _fresh(admin).post("/api/auth/login", json=body).status_code == 200


def test_not_before_setup(client, idp, configure):
    configure(OIDC_AUTO_PROVISION="true")
    assert _sso(client, idp) == "/login?sso_error=sso_setup_needed"


def test_provider_down(admin, idp, monkeypatch):
    from pendel import oidc

    def fail(request):
        raise httpx.ConnectError("no route")

    monkeypatch.setattr(oidc, "http_client", lambda: httpx.Client(transport=httpx.MockTransport(fail)))
    r = _fresh(admin).post("/api/auth/oidc/start", json={})
    assert (r.status_code, r.json()["detail"]) == (502, "sso_unavailable")
