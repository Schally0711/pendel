"""Self-registration: accounts wait for an admin's approval; optional e-mail confirmation."""

from sqlalchemy import func, select

from . import mail
from .auth import new_token
from .db import get_sessionmaker
from .instance import mail_links
from .models import User

MAX_PENDING = 50


def full(db) -> bool:
    """Too many open requests: stop before someone floods the instance."""
    return (db.scalar(select(func.count(User.id)).where(User.pending)) or 0) >= MAX_PENDING


# The functions below run as background tasks (after the response, with their own database
# session), so response times do not reveal whether an address is known.


def notify_admins(user_id: int) -> None:
    with get_sessionmaker()() as db:
        base, user = mail_links(db), db.get(User, user_id)
        if not base or user is None or not user.pending:
            return
        for admin in db.scalars(select(User).where(User.is_admin, User.pending.is_(False))).all():
            mail.try_send(
                admin.email,
                mail.approval_needed(admin.locale, user.display_name, user.email, f"{base}/admin"),
            )


def send_confirmation(user_id: int) -> None:
    with get_sessionmaker()() as db:
        base, user = mail_links(db), db.get(User, user_id)
        if not base or user is None:
            return
        token, user.confirm_token_hash = new_token()
        db.commit()
        mail.try_send(
            user.email,
            mail.confirm_registration(user.locale, user.display_name, f"{base}/confirm/{token}"),
        )


def tell_already_registered(user_id: int) -> None:
    with get_sessionmaker()() as db:
        base, user = mail_links(db), db.get(User, user_id)
        if base and user is not None and not user.pending:
            mail.try_send(
                user.email, mail.already_registered(user.locale, user.display_name, f"{base}/login")
            )
