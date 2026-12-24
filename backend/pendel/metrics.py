"""Prometheus metrics: counters of this process plus gauges read from the database per scrape."""

from collections.abc import Iterator

from prometheus_client import CollectorRegistry, Counter, generate_latest
from prometheus_client.core import GaugeMetricFamily, InfoMetricFamily

REGISTRY = CollectorRegistry()
LOGINS = Counter("pendel_logins", "Login attempts", ["method", "result"], registry=REGISTRY)
MAILS = Counter("pendel_mails", "Outgoing e-mails", ["result"], registry=REGISTRY)
EVENTS = Counter("pendel_events", "Automation events received", ["type"], registry=REGISTRY)

for _method in ("password", "sso"):
    for _result in ("ok", "failed"):
        LOGINS.labels(_method, _result)
for _result in ("ok", "failed"):
    MAILS.labels(_result)


class _Database:
    """Instance-wide numbers, and working time only of people who opted in (`share_metrics`)."""

    def describe(self) -> list:
        return []  # nothing to check at registration time, there may be no database yet

    def collect(self) -> Iterator[GaugeMetricFamily | InfoMetricFamily]:
        from sqlalchemy import func, select

        from . import __version__
        from .db import get_engine, get_sessionmaker
        from .models import LoginSession, User, WorkSession, utcnow

        yield InfoMetricFamily("pendel_build", "Pendel version", {"version": __version__})
        with get_sessionmaker()() as db:

            def count(column, *where) -> int:
                return db.scalar(select(func.count(column)).where(*where)) or 0

            users = GaugeMetricFamily("pendel_users", "User accounts", labels=["state"])
            users.add_metric(["active"], count(User.id, User.pending.is_(False)))
            users.add_metric(["pending"], count(User.id, User.pending))
            yield users
            yield GaugeMetricFamily(
                "pendel_login_sessions",
                "Valid browser logins",
                count(LoginSession.id, LoginSession.expires_at > utcnow()),
            )
            yield GaugeMetricFamily(
                "pendel_running_work_sessions",
                "Work sessions running right now",
                count(WorkSession.id, WorkSession.end.is_(None)),
            )
            if get_engine().dialect.name == "sqlite":
                pages = db.connection().exec_driver_sql("PRAGMA page_count").scalar() or 0
                size = db.connection().exec_driver_sql("PRAGMA page_size").scalar() or 0
                yield GaugeMetricFamily("pendel_database_size_bytes", "Size of the database", pages * size)
            yield from self._people(db)

    def _people(self, db) -> Iterator[GaugeMetricFamily]:
        from sqlalchemy import select

        from .absences import vacation_account
        from .models import User, WorkSession, utcnow
        from .reports import balance, evaluate_range, local_today

        def gauge(name: str, text: str) -> GaugeMetricFamily:
            return GaugeMetricFamily(f"pendel_user_{name}", text, labels=["user_id", "user"])

        working = gauge("working", "1 while a work session is running")
        worked = gauge("worked_today_seconds", "Working time counted today")
        target = gauge("target_today_seconds", "Target working time today")
        flexitime = gauge("balance_seconds", "Flexitime balance including today")
        vacation = gauge("vacation_remaining_days", "Vacation days left this year (planned ones deducted)")
        now = utcnow()
        for user in db.scalars(select(User).where(User.share_metrics, User.pending.is_(False))):
            labels = [str(user.id), user.display_name]
            today = local_today(user, now)
            running = select(WorkSession.id).where(WorkSession.user_id == user.id, WorkSession.end.is_(None))
            result = evaluate_range(db, user, today, today, now)[0]
            working.add_metric(labels, 1 if db.scalar(running.limit(1)) else 0)
            worked.add_metric(labels, result.actual_seconds)
            target.add_metric(labels, result.target * 60)
            flexitime.add_metric(labels, balance(db, user, today, now) * 60)
            vacation.add_metric(labels, vacation_account(db, user, today.year).remaining)
        yield from (working, worked, target, flexitime, vacation)


REGISTRY.register(_Database())


def render() -> bytes:
    return generate_latest(REGISTRY)
