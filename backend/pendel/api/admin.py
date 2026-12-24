"""Admin: invitations and user management."""

import secrets

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from sqlalchemy import select
from starlette.background import BackgroundTask

from .. import __version__, mail, restore
from ..auth import (
    DB,
    AdminUser,
    confirm_identity,
    disable_totp,
    end_other_sessions,
    expires_in,
    mail_limiter,
    new_token,
)
from ..config import get_settings
from ..db import backup_database, get_engine
from ..instance import PUBLIC_URL, REGISTRATION, mail_links, public_url, registration_open, set_value
from ..models import Invitation, User, utcnow
from ..schemas import (
    AdminInstanceOut,
    AdminUserOut,
    AdminUserUpdate,
    InstanceIn,
    InvitationCreate,
    InvitationCreated,
    InvitationOut,
    MailTestResult,
    PasswordResetCreated,
)
from ..users import is_last_admin
from .account import create_reset

router = APIRouter(prefix="/admin", tags=["admin"])


@router.get("/invitations")
def list_invitations(_admin: AdminUser, db: DB) -> list[InvitationOut]:
    rows = db.scalars(select(Invitation).order_by(Invitation.created_at.desc()))
    return [InvitationOut.model_validate(i) for i in rows]


@router.post("/invitations", status_code=status.HTTP_201_CREATED)
def create_invitation(data: InvitationCreate, admin: AdminUser, db: DB) -> InvitationCreated:
    token, token_hash = new_token()
    inv = Invitation(
        token_hash=token_hash, note=data.note, created_by_id=admin.id, expires_at=expires_in(data.valid_days)
    )
    db.add(inv)
    db.commit()
    emailed = None
    if data.email:
        base = mail_links(db)
        emailed = base is not None and mail.try_send(
            data.email, mail.invitation(data.locale, f"{base}/invite/{token}", data.valid_days)
        )
    return InvitationCreated(**InvitationOut.model_validate(inv).model_dump(), token=token, emailed=emailed)


@router.delete("/invitations/{invitation_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_invitation(invitation_id: int, _admin: AdminUser, db: DB) -> None:
    inv = db.get(Invitation, invitation_id)
    if inv is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not_found")
    db.delete(inv)
    db.commit()


@router.get("/users")
def list_users(_admin: AdminUser, db: DB) -> list[AdminUserOut]:
    return [AdminUserOut.model_validate(u) for u in db.scalars(select(User).order_by(User.id))]


@router.delete("/users/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_user(user_id: int, admin: AdminUser, db: DB) -> None:
    if user_id == admin.id:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "cannot_delete_self")
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not_found")
    db.delete(user)
    db.commit()


@router.patch("/users/{user_id}")
def update_user(user_id: int, data: AdminUserUpdate, _admin: AdminUser, db: DB) -> AdminUserOut:
    """Grant or revoke admin rights; there is always at least one admin."""
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not_found")
    if user.pending:
        raise HTTPException(status.HTTP_409_CONFLICT, "account_pending")
    if not data.is_admin and is_last_admin(db, user):
        raise HTTPException(status.HTTP_409_CONFLICT, "last_admin")
    user.is_admin = data.is_admin
    db.commit()
    return AdminUserOut.model_validate(user)


@router.post("/users/{user_id}/approve")
def approve_user(user_id: int, _admin: AdminUser, db: DB, tasks: BackgroundTasks) -> AdminUserOut:
    """Let a self-registered person in (rejecting = deleting the account)."""
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not_found")
    if user.pending:
        user.pending = False
        user.confirm_token_hash = None
        db.commit()
        if base := mail_links(db):
            note = mail.approved(user.locale, user.display_name, f"{base}/login")
            tasks.add_task(mail.try_send, user.email, note)
    return AdminUserOut.model_validate(user)


@router.delete("/users/{user_id}/totp", status_code=status.HTTP_204_NO_CONTENT)
def reset_totp(user_id: int, _admin: AdminUser, db: DB) -> None:
    """Turn off 2FA for a user who lost their device and recovery codes; ends their sessions."""
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not_found")
    disable_totp(db, user)
    end_other_sessions(db, user, None)


@router.post("/users/{user_id}/password-reset", status_code=status.HTTP_201_CREATED)
def create_password_reset(user_id: int, admin: AdminUser, db: DB) -> PasswordResetCreated:
    """One-time link (24 h) to set a new password; earlier unused links of that user become invalid."""
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not_found")
    token, reset = create_reset(db, user, created_by_id=admin.id)
    return PasswordResetCreated(token=token, expires_at=reset.expires_at)


@router.get("/backup")
def download_backup(_admin: AdminUser) -> FileResponse:
    """Consistent copy of the whole database (all users) for moving or reinstalling an instance."""
    folder = get_settings().data_dir / "backups"
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / f"download-{secrets.token_hex(6)}.db"
    if backup_database(get_engine(), "download", tmp) is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "restore_sqlite_only")
    name = f"pendel-backup-{utcnow():%Y-%m-%d}.db"
    return FileResponse(
        tmp,
        media_type="application/vnd.sqlite3",
        filename=name,
        background=BackgroundTask(tmp.unlink, missing_ok=True),
    )


@router.post("/restore", status_code=status.HTTP_204_NO_CONTENT)
async def restore_backup(request: Request, admin: AdminUser, db: DB) -> None:
    """Replace ALL data with an uploaded backup (raw body). Confirmed with the admin's password
    (header X-Confirm-Password, plus X-Confirm-Totp with 2FA)."""
    headers = request.headers
    confirm_identity(db, request, admin, headers.get("x-confirm-password"), headers.get("x-confirm-totp"))
    db.close()
    await _restore_upload(request)


async def _restore_upload(request: Request) -> None:
    try:
        upload = await restore.receive(request.stream())
        await run_in_threadpool(restore.restore, upload)
    except restore.RestoreError as e:
        code = (
            status.HTTP_413_CONTENT_TOO_LARGE
            if str(e) == "request_too_large"
            else status.HTTP_400_BAD_REQUEST
        )
        raise HTTPException(code, str(e)) from None


@router.put("/instance")
def update_instance(data: InstanceIn, _admin: AdminUser, db: DB) -> AdminInstanceOut:
    if "public_url" in data.model_fields_set:
        set_value(db, PUBLIC_URL, data.public_url)
    if data.registration_open is not None:
        set_value(db, REGISTRATION, "1" if data.registration_open else None)
    return _instance(db)


@router.get("/instance")
def get_instance(_admin: AdminUser, db: DB) -> AdminInstanceOut:
    return _instance(db)


def _instance(db: DB) -> AdminInstanceOut:
    s = get_settings()
    return AdminInstanceOut(
        version=__version__,
        public_url=public_url(db),
        mail=s.mail_enabled,
        registration_open=registration_open(db),
        mail_from=s.smtp_from if s.mail_enabled else None,
        mail_server=s.smtp_host if s.mail_enabled else None,
        sso_name=s.oidc_name if s.oidc_enabled else None,
        sso_issuer=s.oidc_issuer if s.oidc_enabled else None,
        password_login=s.password_login_enabled,
        metrics=s.secret("metrics_token") is not None,
    )


@router.post("/mail/test")
def send_test_mail(admin: AdminUser) -> MailTestResult:
    """Send a test message to the admin's own address and report what the server said."""
    mail_limiter.check(f"test:{admin.id}")
    try:
        mail.send(admin.email, mail.test_mail(admin.locale))
    except mail.MailError as e:
        return MailTestResult(ok=False, to=admin.email, error=str(e))
    return MailTestResult(ok=True, to=admin.email)
