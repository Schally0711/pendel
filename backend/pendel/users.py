"""User creation with sensible defaults."""

from datetime import date
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .auth import hash_password, normalize_email
from .models import Employment, Place, PlaceKind, User, WorkModel, utcnow


def create_user(
    db: Session,
    *,
    email: str,
    password: str | None,
    display_name: str,
    locale: str = "de",
    is_admin: bool = False,
    pending: bool = False,
) -> User:
    """Create an account; `password` None = single sign-on only."""
    user = User(
        email=normalize_email(email),
        password_hash=hash_password(password) if password else None,
        display_name=display_name.strip(),
        locale=locale,
        is_admin=is_admin,
        pending=pending,
    )
    today = utcnow().astimezone(ZoneInfo(user.timezone or "Europe/Berlin")).date()
    # Full time, 40 h/week, from the first of the current month so it can be filled in retroactively
    start = date(today.year, today.month, 1)
    user.work_models.append(WorkModel(valid_from=start, name="Vollzeit"))
    db.add(user)
    db.flush()
    db.add(Employment(user_id=user.id, start=start))
    home, office = ("Zuhause", "Büro") if locale == "de" else ("Home", "Office")
    db.add_all(
        [
            Place(user_id=user.id, name=home, kind=PlaceKind.HOME, zone="home"),
            Place(user_id=user.id, name=office, kind=PlaceKind.OFFICE),
        ]
    )
    db.commit()
    return user


def by_email(db: Session, email: str) -> User | None:
    return db.scalar(select(User).where(User.email == normalize_email(email)))


def claim_email(db: Session, email: str) -> bool:
    """Make an address available for someone an admin (or the SSO provider) vouches for.

    An unapproved self-registration must not block them, so it is dropped. False = taken.
    """
    existing = by_email(db, email)
    if existing is None:
        return True
    if not existing.pending:
        return False
    db.delete(existing)
    db.flush()
    return True


def is_last_admin(db: Session, user: User) -> bool:
    others = select(func.count(User.id)).where(User.id != user.id, User.is_admin, User.pending.is_(False))
    return user.is_admin and not db.scalar(others)
