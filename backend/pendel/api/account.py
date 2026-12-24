"""First-run setup, login/logout, own account, accepting invitations."""

import json
from datetime import timedelta

import holidays
from fastapi import APIRouter, BackgroundTasks, HTTPException, Request, Response, status
from sqlalchemy import delete, func, select

from .. import __version__, mail, totp, weekly
from .. import setup as setup_code
from ..auth import (
    DB,
    SESSION_COOKIE,
    CurrentUser,
    client_key,
    confirm_identity,
    current_session,
    disable_totp,
    end_other_sessions,
    end_session,
    hash_password,
    hash_token,
    login,
    login_limiter,
    mail_limiter,
    new_token,
    normalize_email,
    register_limiter,
    reset_limiter,
    start_session,
    verify_password,
)
from ..config import get_settings
from ..db import get_sessionmaker
from ..export import user_export
from ..instance import mail_links, public_url, registration_open
from ..models import Invitation, LoginSession, PasswordReset, RecoveryCode, User, utcnow
from ..registration import full, notify_admins, send_confirmation, tell_already_registered
from ..reports import local_today
from ..schemas import (
    Credentials,
    InstanceOut,
    InvitationCheck,
    LoginOptions,
    LoginSessionOut,
    MailTestResult,
    PasswordChange,
    PasswordConfirm,
    PasswordForgotten,
    PasswordResetCheck,
    PasswordResetIn,
    RecoveryCodes,
    Registration,
    SetupIn,
    SetupStatus,
    TotpEnable,
    TotpSetup,
    TotpStatus,
    UserOut,
    UserUpdate,
)
from ..users import by_email, claim_email, create_user, is_last_admin

router = APIRouter(tags=["account"])


def no_users(db: DB) -> bool:
    return db.scalar(select(func.count(User.id))) == 0


@router.get("/setup")
def setup_status(db: DB) -> SetupStatus:
    return SetupStatus(needed=no_users(db))


@router.post("/setup", status_code=status.HTTP_201_CREATED)
def setup(data: SetupIn, request: Request, response: Response, db: DB) -> UserOut:
    """Create the first (admin) account. Only possible while no user exists, with the setup code
    from the server."""
    if not no_users(db):
        raise HTTPException(status.HTTP_409_CONFLICT, "already_set_up")
    login_limiter.check(client_key(request))
    if not setup_code.check_setup_code(data.setup_code):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "invalid_setup_code")
    user = create_user(db, **data.model_dump(exclude={"setup_code"}), is_admin=True)
    setup_code.finish()
    start_session(db, user, request, response)
    return UserOut.model_validate(user)


@router.post("/setup/restore", status_code=status.HTTP_204_NO_CONTENT)
async def setup_restore(request: Request, db: DB) -> None:
    """Fresh instance: restore a backup instead of creating the first account (setup code in the
    X-Setup-Code header, the backup file as raw body)."""
    if not no_users(db):
        raise HTTPException(status.HTTP_409_CONFLICT, "already_set_up")
    login_limiter.check(client_key(request))
    if not setup_code.check_setup_code(request.headers.get("x-setup-code")):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "invalid_setup_code")
    db.close()
    from .admin import _restore_upload

    await _restore_upload(request)
    setup_code.finish()


@router.get("/instance")
def instance(_user: CurrentUser, db: DB) -> InstanceOut:
    """Instance info for the UI (public address for links)."""
    return InstanceOut(version=__version__, public_url=public_url(db), mail=get_settings().mail_enabled)


@router.get("/auth/options")
def login_options(db: DB) -> LoginOptions:
    settings = get_settings()
    password = settings.password_login_enabled
    return LoginOptions(
        password=password,
        sso=settings.oidc_name if settings.oidc_enabled else None,
        registration=password and registration_open(db),
        password_reset=password and mail_links(db) is not None,
    )


@router.post("/auth/login")
def login_route(data: Credentials, request: Request, response: Response, db: DB) -> UserOut:
    user = login(db, request, data.email, data.password, data.totp)
    start_session(db, user, request, response)
    return UserOut.model_validate(user)


@router.post("/auth/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(request: Request, response: Response, db: DB) -> None:
    end_session(db, request, response)


@router.get("/me")
def me(user: CurrentUser) -> UserOut:
    return UserOut.model_validate(user)


@router.patch("/me")
def update_me(data: UserUpdate, user: CurrentUser, db: DB) -> UserOut:
    if data.subdivision is not None:
        known = holidays.country_holidays(user.country).__class__.subdivisions
        if data.subdivision not in known:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "unknown_subdivision")
    changes = data.model_dump(exclude_unset=True)
    report = changes.pop("weekly_report", None)
    if report and not user.weekly_report:
        weekly.enable(user)
    elif report is False:
        user.weekly_report = False
    for key, value in changes.items():
        if value is not None or key == "subdivision":
            setattr(user, key, value)
    db.commit()
    return UserOut.model_validate(user)


@router.post("/me/password", status_code=status.HTTP_204_NO_CONTENT)
def change_password(data: PasswordChange, request: Request, user: CurrentUser, db: DB) -> None:
    if user.has_password:
        if not verify_password(user.password_hash, data.current_password):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "wrong_password")
    else:  # single sign-on account getting its first password
        confirm_identity(db, request, user, None, None)
    user.password_hash = hash_password(data.new_password)
    db.commit()
    end_other_sessions(db, user, current_session(request))


@router.post("/me/weekly-report/send")
def send_weekly_report(user: CurrentUser, db: DB) -> MailTestResult:
    """Send last week's report right away, e.g. to see what it looks like."""
    mail_limiter.check(f"report:{user.id}")
    week = weekly.monday(local_today(user)) - timedelta(days=7)
    report = weekly.build(db, user, week)
    if report is None:
        return MailTestResult(ok=False, to=user.email, error="nothing_to_report")
    if not mail.try_send(user.email, report):
        return MailTestResult(ok=False, to=user.email, error="mail_failed")
    return MailTestResult(ok=True, to=user.email)


# --- own data: export and deletion ---


@router.get("/me/export")
def export_me(user: CurrentUser, db: DB) -> Response:
    """Everything stored about the current user as JSON (no passwords or tokens)."""
    body = json.dumps(user_export(db, user), ensure_ascii=False, indent=2)
    name = f"pendel-export-{utcnow():%Y-%m-%d}.json"
    return Response(
        body, media_type="application/json", headers={"Content-Disposition": f'attachment; filename="{name}"'}
    )


@router.post("/me/delete", status_code=status.HTTP_204_NO_CONTENT)
def delete_me(data: PasswordConfirm, request: Request, response: Response, user: CurrentUser, db: DB) -> None:
    """Delete the own account with all data. The last admin can't leave while others remain."""
    confirm_identity(db, request, user, data.password, data.totp)
    if is_last_admin(db, user):
        others = db.scalar(select(func.count(User.id)).where(User.id != user.id)) or 0
        if others:
            raise HTTPException(status.HTTP_409_CONFLICT, "last_admin")
    db.delete(user)
    db.commit()
    response.delete_cookie(SESSION_COOKIE, path="/")


# --- login sessions ---


@router.get("/me/sessions")
def list_sessions(request: Request, user: CurrentUser, db: DB) -> list[LoginSessionOut]:
    current = current_session(request)
    rows = db.scalars(
        select(LoginSession)
        .where(LoginSession.user_id == user.id, LoginSession.expires_at > utcnow())
        .order_by(LoginSession.created_at.desc())
    )
    return [
        LoginSessionOut.model_validate(s).model_copy(
            update={"current": current is not None and s.id == current.id}
        )
        for s in rows
    ]


@router.delete("/me/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
def end_login_session(session_id: int, user: CurrentUser, db: DB) -> None:
    row = db.get(LoginSession, session_id)
    if row is None or row.user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not_found")
    db.delete(row)
    db.commit()


@router.delete("/me/sessions", status_code=status.HTTP_204_NO_CONTENT)
def end_all_other_sessions(request: Request, user: CurrentUser, db: DB) -> None:
    end_other_sessions(db, user, current_session(request))


# --- two-factor authentication ---


def _new_recovery_codes(db: DB, user: User) -> list[str]:
    db.execute(delete(RecoveryCode).where(RecoveryCode.user_id == user.id))
    codes = totp.new_recovery_codes()
    db.add_all(RecoveryCode(user_id=user.id, code_hash=totp.hash_recovery_code(c)) for c in codes)
    db.commit()
    return codes


@router.get("/me/totp")
def totp_status(user: CurrentUser, db: DB) -> TotpStatus:
    left = db.scalar(
        select(func.count(RecoveryCode.id)).where(
            RecoveryCode.user_id == user.id, RecoveryCode.used_at.is_(None)
        )
    )
    return TotpStatus(enabled=user.totp_enabled, recovery_codes_left=left or 0)


@router.post("/me/totp/setup")
def totp_setup(data: PasswordConfirm, request: Request, user: CurrentUser, db: DB) -> TotpSetup:
    """Start enabling 2FA: a new secret that becomes active once a code from it is confirmed."""
    if user.totp_enabled:
        raise HTTPException(status.HTTP_409_CONFLICT, "totp_already_enabled")
    if not user.has_password:  # the second factor belongs to the password login
        raise HTTPException(status.HTTP_409_CONFLICT, "password_needed")
    confirm_identity(db, request, user, data.password, data.totp)
    user.totp_secret = totp.new_secret()
    db.commit()
    return TotpSetup(secret=user.totp_secret, uri=totp.provisioning_uri(user.totp_secret, user.email))


@router.post("/me/totp/enable")
def totp_enable(data: TotpEnable, request: Request, user: CurrentUser, db: DB) -> RecoveryCodes:
    if user.totp_enabled:
        raise HTTPException(status.HTTP_409_CONFLICT, "totp_already_enabled")
    step = totp.verify(user.totp_secret, data.code, None) if user.totp_secret else None
    if step is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "invalid_totp")
    user.totp_enabled_at = utcnow()
    user.totp_last_step = step
    codes = _new_recovery_codes(db, user)
    end_other_sessions(db, user, current_session(request))
    return RecoveryCodes(codes=codes)


@router.post("/me/totp/disable", status_code=status.HTTP_204_NO_CONTENT)
def totp_disable(data: PasswordConfirm, request: Request, user: CurrentUser, db: DB) -> None:
    if not user.totp_enabled:
        return
    confirm_identity(db, request, user, data.password, data.totp)
    disable_totp(db, user)


@router.post("/me/totp/recovery-codes")
def totp_recovery_codes(data: PasswordConfirm, request: Request, user: CurrentUser, db: DB) -> RecoveryCodes:
    if not user.totp_enabled:
        raise HTTPException(status.HTTP_409_CONFLICT, "totp_not_enabled")
    confirm_identity(db, request, user, data.password, data.totp)
    return RecoveryCodes(codes=_new_recovery_codes(db, user))


def open_reset(db: DB, token: str) -> PasswordReset | None:
    row = db.scalar(select(PasswordReset).where(PasswordReset.token_hash == hash_token(token)))
    if row is None or row.used_at is not None or row.expires_at < utcnow():
        return None
    return row


def _mail_reset_link(email: str) -> None:
    """Background task: the response is the same whether the account exists or not."""
    with get_sessionmaker()() as db:
        base, user = mail_links(db), by_email(db, email)
        # Accounts without a password log in via SSO; a mailbox must not become a way around it
        if not base or user is None or user.pending or not user.has_password:
            return
        token, _ = create_reset(db, user, created_by_id=None)
        link = f"{base}/reset/{token}"
        mail.try_send(user.email, mail.password_reset(user.locale, user.display_name, link, RESET_LINK_HOURS))


@router.post("/password-reset", status_code=status.HTTP_202_ACCEPTED)
def forgot_password(data: PasswordForgotten, request: Request, tasks: BackgroundTasks, db: DB) -> dict:
    """Send a reset link by e-mail (if the address has an account)."""
    if not get_settings().password_login_enabled or mail_links(db) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "mail_not_configured")
    reset_limiter.check(client_key(request))
    try:
        reset_limiter.check(f"account:{normalize_email(data.email)}")
    except HTTPException:
        return {}  # the mailbox got enough links; don't tell that apart either
    tasks.add_task(_mail_reset_link, data.email)
    return {}


RESET_LINK_HOURS = 24


def create_reset(db: DB, user: User, *, created_by_id: int | None) -> tuple[str, PasswordReset]:
    """New reset link; the earlier unused ones of that user become invalid."""
    for old in db.scalars(
        select(PasswordReset).where(PasswordReset.user_id == user.id, PasswordReset.used_at.is_(None))
    ):
        old.used_at = utcnow()
    token, token_hash = new_token()
    reset = PasswordReset(
        user_id=user.id,
        token_hash=token_hash,
        created_by_id=created_by_id,
        expires_at=utcnow() + timedelta(hours=RESET_LINK_HOURS),
    )
    db.add(reset)
    db.commit()
    return token, reset


@router.get("/password-reset/{token}")
def check_password_reset(token: str, db: DB) -> PasswordResetCheck:
    row = open_reset(db, token)
    user = db.get(User, row.user_id) if row else None
    return PasswordResetCheck(valid=user is not None, display_name=user.display_name if user else "")


@router.post("/password-reset/{token}", status_code=status.HTTP_204_NO_CONTENT)
def use_password_reset(token: str, data: PasswordResetIn, request: Request, db: DB) -> None:
    """Set a new password with an admin's reset link. Signs out everywhere; 2FA stays as it is."""
    login_limiter.check(client_key(request))
    row = open_reset(db, token)
    user = db.get(User, row.user_id) if row else None
    if row is None or user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "reset_link_invalid")
    user.password_hash = hash_password(data.new_password)
    row.used_at = utcnow()
    db.commit()
    end_other_sessions(db, user, None)


def open_invitation(db: DB, token: str) -> Invitation | None:
    inv = db.scalar(select(Invitation).where(Invitation.token_hash == hash_token(token)))
    if inv is None or inv.used_at is not None or inv.expires_at < utcnow():
        return None
    return inv


@router.get("/invitations/{token}")
def check_invitation(token: str, db: DB) -> InvitationCheck:
    inv = open_invitation(db, token)
    return InvitationCheck(valid=inv is not None, note=inv.note if inv else "")


@router.post("/invitations/{token}/accept", status_code=status.HTTP_201_CREATED)
def accept_invitation(
    token: str, data: Registration, request: Request, response: Response, db: DB
) -> UserOut:
    login_limiter.check(client_key(request))
    inv = open_invitation(db, token)
    if inv is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "invitation_invalid")
    if not get_settings().password_login_enabled:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "password_login_disabled")
    if not claim_email(db, data.email):
        raise HTTPException(status.HTTP_409_CONFLICT, "email_taken")
    user = create_user(db, **data.model_dump())
    inv.used_at = utcnow()
    inv.used_by_id = user.id
    db.commit()
    start_session(db, user, request, response)
    return UserOut.model_validate(user)


# --- self-registration (needs an admin's approval) ---


@router.post("/register", status_code=status.HTTP_202_ACCEPTED)
def register(data: Registration, request: Request, tasks: BackgroundTasks, db: DB) -> dict:
    """Ask for an account. The answer never tells whether the address is already known."""
    if no_users(db) or not registration_open(db) or not get_settings().password_login_enabled:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "registration_closed")
    register_limiter.check(client_key(request))
    if full(db):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "registration_full")
    existing = by_email(db, data.email)
    if existing is not None:
        hash_password(data.password)  # same effort as creating an account
        waiting = existing.pending and not existing.email_confirmed  # the first mail may have got lost
        tasks.add_task(send_confirmation if waiting else tell_already_registered, existing.id)
        return {}
    user = create_user(db, **data.model_dump(), pending=True)
    if mail_links(db) is None:
        return {}
    # Unconfirmed from the start, so the admins only hear about people who own the address
    _, user.confirm_token_hash = new_token()
    db.commit()
    tasks.add_task(send_confirmation, user.id)
    return {}


@router.post("/register/confirm/{token}", status_code=status.HTTP_204_NO_CONTENT)
def confirm_registration(token: str, request: Request, tasks: BackgroundTasks, db: DB) -> None:
    login_limiter.check(client_key(request))
    user = db.scalar(select(User).where(User.confirm_token_hash == hash_token(token)))
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "confirm_link_invalid")
    user.confirm_token_hash = None
    db.commit()
    if user.pending:
        tasks.add_task(notify_admins, user.id)
