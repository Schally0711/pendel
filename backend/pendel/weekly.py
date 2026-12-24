"""Weekly report by e-mail: the previous week, sent on Monday morning in the person's time zone."""

import logging
import time as clock
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import mail
from .absences import periods, vacation_account
from .config import get_settings
from .instance import mail_links
from .models import DayKind, PlaceKind, User, utcnow
from .reports import DayReport, balance, evaluate_days

log = logging.getLogger("uvicorn.error")

SEND_AT = time(7, 0)
CATCH_UP = timedelta(days=2)  # after an outage the report is still sent until Wednesday morning
RETRY_SECONDS = 60 * 60
UPCOMING_DAYS = 14
_failed: dict[int, float] = {}  # user id -> time of the last failed attempt

WEEKDAYS = {
    "de": ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"],
    "en": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
}
KINDS = {
    DayKind.VACATION: ("Urlaub", "Vacation"),
    DayKind.VACATION_HALF: ("Halber Urlaubstag", "Half day of vacation"),
    DayKind.SICK: ("Krank", "Sick"),
    DayKind.FLEX_DAY: ("Gleittag", "Flex day"),
    DayKind.SPECIAL_LEAVE: ("Sonderurlaub", "Special leave"),
    DayKind.RELEASE: ("Freistellung", "Release from work"),
    DayKind.SICK_CHILD: ("Kind krank", "Sick child"),
    DayKind.TRAINING: ("Fortbildung", "Training"),
    DayKind.PARENTAL_LEAVE: ("Elternzeit", "Parental leave"),
    DayKind.UNPAID_LEAVE: ("Unbezahlter Urlaub", "Unpaid leave"),
    DayKind.PUBLIC_HOLIDAY: ("Feiertag", "Public holiday"),
}
PLACES = {
    PlaceKind.HOME: ("Homeoffice", "Home office"),
    PlaceKind.OFFICE: ("Büro", "Office"),
    PlaceKind.OTHER: ("Unterwegs", "Elsewhere"),
}


def monday(day: date) -> date:
    return day - timedelta(days=day.weekday())


def _hm(minutes: int, sign: bool = False) -> str:
    prefix = "-" if minutes < 0 else "+" if sign and minutes > 0 else ""
    return f"{prefix}{abs(minutes) // 60}:{abs(minutes) % 60:02d} h"


def _days(value: float, locale: str) -> str:
    text = f"{value:g}"
    return text if locale == "en" else text.replace(".", ",")


def _date(day: date, locale: str) -> str:
    return f"{day:%d %b}" if locale == "en" else f"{day:%d.%m.}"


def _what(d: DayReport, i: int) -> str:
    """Where someone worked or why not."""
    parts = [PLACES[k][i] for k in d.kinds]
    if d.entry in KINDS:
        parts.append(KINDS[d.entry][i])
    elif d.holiday and d.entry != DayKind.WORKDAY:
        parts.append(d.holiday)
    return ", ".join(parts) or "–"


def build(db: Session, user: User, week: date, now: datetime | None = None) -> mail.Mail | None:
    """Report for the week starting on `week` (a Monday); None if there is nothing to report."""
    en = user.locale == "en"
    i = 1 if en else 0
    end = week + timedelta(days=6)
    days = evaluate_days(db, user, week, end, now)
    if not any(d.result.target or d.result.actual or d.entry for d in days):
        return None
    actual, target = sum(d.result.actual for d in days), sum(d.result.target for d in days)
    number = week.isocalendar().week
    vacation = vacation_account(db, user, end.year)
    warnings = sum(1 for d in days if d.result.warnings)
    commute = sum(d.result.commute for d in days)

    facts = [
        ("Worked" if en else "Gearbeitet", f"{_hm(actual)} / {_hm(target)}"),
        ("Difference" if en else "Differenz", _hm(actual - target, sign=True)),
        ("Flexitime balance" if en else "Gleitzeitkonto", _hm(balance(db, user, end, now), sign=True)),
        (
            f"Vacation left {end.year}" if en else f"Resturlaub {end.year}",
            f"{_days(vacation.remaining, user.locale)} {'days' if en else 'Tage'}",
        ),
    ]
    if commute:
        facts.append(("Commute" if en else "Arbeitsweg", _hm(commute)))
    if warnings:
        label = "Days with break/working time notices" if en else "Tage mit Hinweis zu Pausen/Arbeitszeit"
        facts.append((label, str(warnings)))

    table = [["Day", "Worked", "Target", ""] if en else ["Tag", "Gearbeitet", "Soll", ""]]
    for d in days:
        r = d.result
        if r.day.weekday() >= 5 and not (r.target or r.actual or d.entry):
            continue
        name = f"{WEEKDAYS['en' if en else 'de'][r.day.weekday()]} {_date(r.day, user.locale)}"
        table.append([name, _hm(r.actual), _hm(r.target), _what(d, i)])

    text = []
    coming = periods(db, user, end + timedelta(days=1), end + timedelta(days=UPCOMING_DAYS))
    names = []
    for p in coming:
        span = _date(p.start, user.locale)
        if p.end != p.start:
            span += f" – {_date(p.end, user.locale)}"
        if p.kind in KINDS:
            names.append(f"{KINDS[p.kind][i]} ({span})")
    if names:
        text.append(("Coming up: " if en else "Demnächst: ") + ", ".join(names))

    link = mail_links(db)
    title = (
        f"Your week {number} ({_date(week, 'en')} – {_date(end, 'en')})"
        if en
        else f"Deine Woche {number} ({_date(week, 'de')} – {_date(end, 'de')})"
    )
    return mail.Mail(
        subject=f"Pendel: {'week' if en else 'Woche'} {number}, {_hm(actual)} / {_hm(target)}",
        title=title,
        paragraphs=text,
        facts=facts,
        table=table,
        button=("Open Pendel" if en else "Pendel öffnen", f"{link}/history") if link else None,
        footer="You can turn this report off in Pendel under your account."
        if en
        else "Du kannst diesen Bericht in Pendel unter „Konto“ abbestellen.",
    )


def due_week(user: User, now: datetime) -> date | None:
    """Monday of the week to report now, or None."""
    tz = ZoneInfo(user.timezone)
    this_monday = monday(now.astimezone(tz).date())
    start = datetime.combine(this_monday, SEND_AT, tz)
    week = this_monday - timedelta(days=7)
    if not start <= now < start + CATCH_UP:
        return None
    if user.weekly_report_week is not None and user.weekly_report_week >= week:
        return None
    return week


def enable(user: User, now: datetime | None = None) -> None:
    """Turn the report on; the first one covers the current week."""
    today = (now or utcnow()).astimezone(ZoneInfo(user.timezone)).date()
    user.weekly_report = True
    user.weekly_report_week = monday(today) - timedelta(days=7)


def send_due(db: Session, now: datetime | None = None) -> int:
    """Send all due reports; returns how many were sent. A failed one is retried hourly."""
    if not get_settings().mail_enabled:
        return 0
    now = now or utcnow()
    sent = 0
    for user in db.scalars(select(User).where(User.weekly_report, User.pending.is_(False))).all():
        week = due_week(user, now)
        if week is None or clock.monotonic() - _failed.get(user.id, -RETRY_SECONDS) < RETRY_SECONDS:
            continue
        try:
            report = build(db, user, week, now)
            if report is not None:
                mail.send(user.email, report)
                sent += 1
        except mail.MailError:
            _failed[user.id] = clock.monotonic()
            continue
        except Exception:  # one person's data must not stop everybody else's report
            log.exception("Weekly report for user %s failed", user.id)
            _failed[user.id] = clock.monotonic()
            continue
        _failed.pop(user.id, None)
        user.weekly_report_week = week
        db.commit()
    return sent
