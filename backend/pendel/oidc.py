"""OpenID Connect relying party: authorization code flow with PKCE, state and nonce.

Protocol only, no database: `begin()` creates the provider URL, `finish()` turns the callback into
verified claims. Pending logins are kept in memory (one process, 10 minutes) and are bound to the
browser by an HttpOnly cookie.
"""

import base64
import hashlib
import secrets
import time
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.parse import quote, urlencode

import httpx2 as httpx
import jwt

from .config import get_settings

# Signatures only: "none" and HMAC (keyed with the client secret) are not accepted
ALGORITHMS = ["RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "ES512", "EdDSA"]
TIMEOUT = 10
FLOW_SECONDS = 10 * 60
MAX_FLOWS = 1000
METADATA_SECONDS = 60 * 60

Mode = Literal["login", "invite", "link", "reauth"]


class OidcError(Exception):
    """Login failed; `code` is shown to the person, `detail` is for the server log."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


@dataclass
class Flow:
    mode: Mode
    redirect_uri: str
    locale: str = "de"
    user_id: int | None = None  # link, reauth: who started it
    invitation: str | None = None  # invite: the raw invitation token
    state: str = field(default_factory=lambda: secrets.token_urlsafe(32))
    nonce: str = field(default_factory=lambda: secrets.token_urlsafe(32))
    verifier: str = field(default_factory=lambda: secrets.token_urlsafe(64))
    expires: float = field(default_factory=lambda: time.monotonic() + FLOW_SECONDS)


@dataclass
class Claims:
    issuer: str
    subject: str
    email: str | None
    name: str | None
    groups: set[str]


_flows: dict[str, Flow] = {}
_metadata: tuple[float, dict[str, Any]] | None = None
_keys: dict[str, Any] = {}


def reset() -> None:
    """Forget cached provider data and pending logins (tests)."""
    global _metadata
    _metadata = None
    _keys.clear()
    _flows.clear()


def http_client() -> httpx.Client:
    return httpx.Client(timeout=TIMEOUT, follow_redirects=False)


def _json(response: httpx.Response, what: str) -> dict[str, Any]:
    if response.status_code != 200:
        raise OidcError("sso_failed", f"{what}: HTTP {response.status_code} {response.text[:200]}")
    try:
        data = response.json()
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise OidcError("sso_failed", f"{what}: no JSON object")
    return data


def metadata(client: httpx.Client) -> dict[str, Any]:
    global _metadata
    if _metadata and _metadata[0] > time.monotonic():
        return _metadata[1]
    issuer = get_settings().oidc_issuer or ""
    data = _json(client.get(issuer.rstrip("/") + "/.well-known/openid-configuration"), "discovery")
    if str(data.get("issuer", "")).rstrip("/") != issuer.rstrip("/"):
        raise OidcError("sso_failed", f"issuer is {data.get('issuer')!r}, configured is {issuer!r}")
    for key in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
        if not isinstance(data.get(key), str):
            raise OidcError("sso_failed", f"discovery: {key} missing")
    _metadata = (time.monotonic() + METADATA_SECONDS, data)
    return data


def begin(flow: Flow) -> tuple[str, str]:
    """Remember the flow; returns (cookie value, provider URL to open)."""
    settings = get_settings()
    try:
        with http_client() as client:
            meta = metadata(client)
    except (httpx.HTTPError, httpx.InvalidURL) as e:
        raise OidcError("sso_unavailable", f"{type(e).__name__}: {e}") from e
    now = time.monotonic()
    for key in [k for k, f in _flows.items() if f.expires < now]:
        del _flows[key]
    while len(_flows) >= MAX_FLOWS:
        del _flows[next(iter(_flows))]
    cookie = secrets.token_urlsafe(32)
    _flows[cookie] = flow
    challenge = base64.urlsafe_b64encode(hashlib.sha256(flow.verifier.encode()).digest()).rstrip(b"=")
    params = {
        "response_type": "code",
        "client_id": settings.oidc_client_id,
        "redirect_uri": flow.redirect_uri,
        "scope": settings.oidc_scopes,
        "state": flow.state,
        "nonce": flow.nonce,
        "code_challenge": challenge.decode(),
        "code_challenge_method": "S256",
    }
    if flow.mode == "reauth":
        params["prompt"] = "login"
    url = meta["authorization_endpoint"]
    return cookie, f"{url}{'&' if '?' in url else '?'}{urlencode(params)}"


def take_flow(cookie: str | None, state: str | None) -> Flow:
    """The pending login of this browser; every flow can be used once."""
    flow = _flows.pop(cookie, None) if cookie else None
    if flow is None or flow.expires < time.monotonic():
        raise OidcError("sso_expired")
    if not state or not secrets.compare_digest(flow.state.encode(), state.encode()):
        raise OidcError("sso_expired", "state mismatch")
    return flow


def _exchange(client: httpx.Client, meta: dict[str, Any], flow: Flow, code: str) -> dict[str, Any]:
    settings = get_settings()
    client_id, secret = settings.oidc_client_id or "", settings.secret("oidc_client_secret")
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": flow.redirect_uri,
        "code_verifier": flow.verifier,
    }
    auth = None
    methods = meta.get("token_endpoint_auth_methods_supported") or ["client_secret_basic"]
    if secret and "client_secret_basic" in methods:
        auth = httpx.BasicAuth(quote(client_id, safe=""), quote(secret, safe=""))
    else:
        form["client_id"] = client_id
        if secret:
            form["client_secret"] = secret
    args = {"auth": auth} if auth else {}
    return _json(client.post(meta["token_endpoint"], data=form, **args), "token endpoint")


def _signing_key(client: httpx.Client, meta: dict[str, Any], header: dict[str, Any]) -> Any:
    kid = header.get("kid")

    def find() -> Any:
        if kid is not None:
            return _keys.get(kid)
        return next(iter(_keys.values())) if len(_keys) == 1 else None

    if (key := find()) is None:  # first login or rotated keys
        data = _json(client.get(meta["jwks_uri"]), "jwks")
        _keys.clear()
        for n, jwk in enumerate(jwt.PyJWKSet.from_dict(data).keys):
            if jwk.public_key_use in (None, "sig"):
                _keys[jwk.key_id or f"#{n}"] = jwk
        key = find()
    if key is None:
        raise OidcError("sso_failed", f"no signing key for kid {kid!r}")
    return key


def _verify(client: httpx.Client, meta: dict[str, Any], flow: Flow, raw: str) -> dict[str, Any]:
    client_id = get_settings().oidc_client_id
    header = jwt.get_unverified_header(raw)
    if header.get("alg") not in ALGORITHMS:
        raise OidcError(
            "sso_failed",
            f"ID token signed with {header.get('alg')!r}; the provider needs an asymmetric signing key",
        )
    claims = jwt.decode(
        raw,
        _signing_key(client, meta, header),
        algorithms=ALGORITHMS,
        audience=client_id,
        issuer=meta["issuer"],
        leeway=60,
        options={"require": ["iss", "sub", "aud", "exp", "iat"]},
    )
    if not secrets.compare_digest(str(claims.get("nonce", "")).encode(), flow.nonce.encode()):
        raise OidcError("sso_failed", "nonce mismatch")
    if claims.get("azp", client_id) != client_id:
        raise OidcError("sso_failed", "token was issued to another client")
    if flow.mode == "reauth" and "auth_time" in claims:
        auth_time = claims["auth_time"]
        if not isinstance(auth_time, int | float) or auth_time < time.time() - FLOW_SECONDS - 60:
            raise OidcError("sso_failed", "the provider did not ask for a new login")
    return claims


def finish(flow: Flow, code: str) -> Claims:
    """Redeem the authorization code and return the verified claims."""
    settings = get_settings()
    try:
        with http_client() as client:
            meta = metadata(client)
            tokens = _exchange(client, meta, flow, code)
            if not isinstance(tokens.get("id_token"), str):
                raise OidcError("sso_failed", "no ID token (is the scope 'openid' allowed?)")
            claims = _verify(client, meta, flow, tokens["id_token"])
            missing = (
                "email" not in claims or "name" not in claims or settings.oidc_groups_claim not in claims
            )
            if missing and meta.get("userinfo_endpoint") and tokens.get("access_token"):
                headers = {"Authorization": f"Bearer {tokens['access_token']}"}
                info = _json(client.get(meta["userinfo_endpoint"], headers=headers), "userinfo")
                if info.get("sub") != claims["sub"]:
                    raise OidcError("sso_failed", "userinfo belongs to someone else")
                claims = info | claims
    except (httpx.HTTPError, httpx.InvalidURL) as e:
        raise OidcError("sso_unavailable", f"{type(e).__name__}: {e}") from e
    except jwt.PyJWTError as e:
        raise OidcError("sso_failed", f"ID token: {type(e).__name__}: {e}") from e
    groups = claims.get(settings.oidc_groups_claim)
    if isinstance(groups, str):
        groups = [groups]
    name = claims.get("name") or claims.get("preferred_username")
    email = claims.get("email")
    return Claims(
        issuer=meta["issuer"],
        subject=str(claims["sub"]),
        email=email if isinstance(email, str) else None,
        name=name if isinstance(name, str) else None,
        groups={str(g) for g in groups} if isinstance(groups, list) else set(),
    )
