"""Single sign-on: starting a login, the provider's callback, linked identities."""

import logging
import re
from urllib.parse import urlsplit

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse
from sqlalchemy import func, select

from .. import metrics, oidc
from ..auth import (
    DB,
    CurrentUser,
    _secure_cookie,
    client_key,
    confirm_identity,
    current_user,
    end_session,
    sso_limiter,
    start_session,
)
from ..config import get_settings
from ..instance import public_url, registration_open
from ..models import User, UserIdentity, utcnow
from ..registration import full, notify_admins
from ..schemas import EMAIL_PATTERN, IdentityOut, SsoStart, SsoUrl
from ..users import by_email, claim_email, create_user, is_last_admin
from .account import no_users, open_invitation

log = logging.getLogger("uvicorn.error")
router = APIRouter(tags=["sso"])

COOKIE = "pendel_sso"
COOKIE_PATH = "/api/auth/oidc"
CALLBACK = f"{COOKIE_PATH}/callback"


def _redirect_uri(request: Request, db: DB) -> str:
    """Callback on the address the person is using, so an instance can have several (internal and
    public). The provider only accepts registered ones, so a forged Host header leads nowhere."""
    base = str(request.base_url).rstrip("/")
    public = public_url(db)
    if public and urlsplit(public).netloc == urlsplit(base).netloc:
        base = public  # knows about HTTPS even if the proxy doesn't tell
    return base + CALLBACK


@router.post("/auth/oidc/start")
def start(data: SsoStart, request: Request, response: Response, db: DB) -> SsoUrl:
    """Begin a login; the browser then opens the returned provider URL."""
    if not get_settings().oidc_enabled:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "sso_not_configured")
    sso_limiter.check(client_key(request))
    flow = oidc.Flow(mode=data.mode, redirect_uri=_redirect_uri(request, db), locale=data.locale)
    if data.mode in ("link", "reauth"):
        user = current_user(request, db)
        if data.mode == "link":
            confirm_identity(db, request, user, data.password, data.totp)
        flow.user_id = user.id
    elif data.mode == "invite":
        if open_invitation(db, data.invitation or "") is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "invitation_invalid")
        flow.invitation = data.invitation
    try:
        cookie, url = oidc.begin(flow)
    except oidc.OidcError as e:
        log.warning("SSO start failed: %s", e)
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, e.code) from None
    response.set_cookie(
        COOKIE,
        cookie,
        max_age=oidc.FLOW_SECONDS,
        httponly=True,
        samesite="lax",
        secure=_secure_cookie(request),
        path=COOKIE_PATH,
    )
    return SsoUrl(url=url)


@router.get("/auth/oidc/callback", include_in_schema=False)
def callback(
    request: Request,
    db: DB,
    tasks: BackgroundTasks,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
) -> RedirectResponse:
    """The provider sends the browser back here; always ends in a redirect into the app."""
    page = "/login"
    try:
        if not get_settings().oidc_enabled:
            raise oidc.OidcError("sso_failed", "not configured")
        flow = oidc.take_flow(request.cookies.get(COOKIE), state)
        if flow.mode in ("link", "reauth"):
            page = "/account"
        if error or not code:
            raise oidc.OidcError(
                "sso_cancelled" if error == "access_denied" else "sso_failed", str(error)[:200]
            )
        response = _complete(db, request, tasks, flow, oidc.finish(flow, code))
    except oidc.OidcError as e:
        log.warning("SSO login failed: %s", e)
        metrics.LOGINS.labels("sso", "failed").inc()
        response = RedirectResponse(f"{page}?sso_error={e.code}", status.HTTP_303_SEE_OTHER)
    response.delete_cookie(COOKIE, path=COOKIE_PATH)
    return response


def _identity(db: DB, claims: oidc.Claims) -> UserIdentity | None:
    return db.scalar(
        select(UserIdentity).where(
            UserIdentity.issuer == claims.issuer, UserIdentity.subject == claims.subject
        )
    )


def _attach(db: DB, user: User, claims: oidc.Claims) -> UserIdentity:
    identity = UserIdentity(
        user_id=user.id,
        issuer=claims.issuer,
        subject=claims.subject,
        label=(claims.email or claims.name or "")[:255],
        last_login_at=utcnow(),
    )
    db.add(identity)
    return identity


def _new_user(db: DB, flow: oidc.Flow, claims: oidc.Claims, *, vouched: bool) -> User:
    email = (claims.email or "").strip()
    if not re.fullmatch(EMAIL_PATTERN, email) or len(email) > 255:
        raise oidc.OidcError("sso_no_email")
    # An existing account is never taken over by its e-mail address: its owner links it themselves
    free = claim_email(db, email) if vouched else by_email(db, email) is None
    if not free:
        raise oidc.OidcError("sso_email_taken")
    user = create_user(
        db,
        email=email,
        password=None,
        display_name=(claims.name or email.partition("@")[0]).strip()[:100] or email[:100],
        locale=flow.locale,
        pending=not vouched,
    )
    _attach(db, user, claims)
    db.commit()
    return user


def _sync_admin(db: DB, user: User, claims: oidc.Claims) -> None:
    group = get_settings().oidc_admin_group
    if not group:
        return
    wanted = group in claims.groups
    if user.is_admin and not wanted and is_last_admin(db, user):
        log.warning("User %s is not in the SSO admin group but stays admin: there is no other one", user.id)
        return
    user.is_admin = wanted


def _complete(
    db: DB, request: Request, tasks: BackgroundTasks, flow: oidc.Flow, claims: oidc.Claims
) -> RedirectResponse:
    settings = get_settings()
    if no_users(db):
        raise oidc.OidcError("sso_setup_needed")
    if settings.oidc_allowed_group and settings.oidc_allowed_group not in claims.groups:
        raise oidc.OidcError("sso_not_allowed")
    identity = _identity(db, claims)
    if flow.mode in ("link", "reauth"):
        return _own_account(db, request, flow, claims, identity)

    target = "/"
    if identity is not None:
        user = db.get_one(User, identity.user_id)
    else:
        invitation = open_invitation(db, flow.invitation) if flow.invitation else None
        if flow.mode == "invite" and invitation is None:
            raise oidc.OidcError("invitation_invalid")
        if invitation is not None or settings.oidc_auto_provision:
            user = _new_user(db, flow, claims, vouched=True)
            if invitation is not None:
                invitation.used_at = utcnow()
                invitation.used_by_id = user.id
            target = "/settings"
        elif registration_open(db):
            if full(db):
                raise oidc.OidcError("registration_full")
            user = _new_user(db, flow, claims, vouched=False)
            tasks.add_task(notify_admins, user.id)
        else:
            raise oidc.OidcError("sso_no_account")
        identity = _identity(db, claims)
    if user.pending:
        db.commit()
        return RedirectResponse("/login?pending=1", status.HTTP_303_SEE_OTHER)
    _sync_admin(db, user, claims)
    assert identity is not None
    identity.last_login_at = utcnow()
    identity.label = (claims.email or claims.name or identity.label)[:255]
    db.commit()
    return _logged_in(db, request, user, target)


def _logged_in(db: DB, request: Request, user: User, target: str) -> RedirectResponse:
    response = RedirectResponse(target, status.HTTP_303_SEE_OTHER)
    end_session(db, request, response)  # replaces the session this browser may still have
    start_session(db, user, request, response)
    metrics.LOGINS.labels("sso", "ok").inc()
    return response


def _own_account(
    db: DB, request: Request, flow: oidc.Flow, claims: oidc.Claims, identity: UserIdentity | None
) -> RedirectResponse:
    """Link the identity to, or confirm the identity of, the person who started the flow."""
    try:
        user = current_user(request, db)
    except HTTPException:
        raise oidc.OidcError("sso_expired") from None
    if user.id != flow.user_id:
        raise oidc.OidcError("sso_expired")
    if identity is not None and identity.user_id != user.id:
        raise oidc.OidcError("sso_identity_taken" if flow.mode == "link" else "sso_wrong_account")
    if flow.mode == "reauth":
        if identity is None:
            raise oidc.OidcError("sso_wrong_account")
        return _logged_in(db, request, user, "/account?sso=confirmed")
    if identity is None:
        _attach(db, user, claims)
        db.commit()
    return RedirectResponse("/account?sso=linked", status.HTTP_303_SEE_OTHER)


@router.get("/me/identities")
def list_identities(user: CurrentUser, db: DB) -> list[IdentityOut]:
    rows = db.scalars(
        select(UserIdentity).where(UserIdentity.user_id == user.id).order_by(UserIdentity.created_at)
    )
    return [IdentityOut.model_validate(r) for r in rows]


@router.delete("/me/identities/{identity_id}", status_code=status.HTTP_204_NO_CONTENT)
def unlink(identity_id: int, user: CurrentUser, db: DB) -> None:
    row = db.get(UserIdentity, identity_id)
    if row is None or row.user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not_found")
    count = db.scalar(select(func.count(UserIdentity.id)).where(UserIdentity.user_id == user.id)) or 0
    if count <= 1 and not (user.has_password and get_settings().password_login_enabled):
        raise HTTPException(status.HTTP_409_CONFLICT, "last_login_method")
    db.delete(row)
    db.commit()
