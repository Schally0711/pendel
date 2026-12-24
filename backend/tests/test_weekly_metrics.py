from datetime import UTC, date, datetime

import pytest
from sqlalchemy import select

from pendel import weekly
from pendel.db import get_sessionmaker
from pendel.models import User

MONDAY_7 = datetime(2026, 12, 21, 6, 0, tzinfo=UTC)  # 07:00 in Berlin
WEEK = date(2026, 12, 14)


@pytest.fixture
def worker(admin):
    """Admin with a week of data: 9 h minus 30 min on Monday, vacation on Tuesday."""
    model = admin.get("/api/work-models").json()[0]
    admin.put(f"/api/work-models/{model['id']}", json=model | {"valid_from": "2026-12-01"})
    s = {"kind": "home", "start": "2026-12-14T08:00:00+01:00", "end": "2026-12-14T17:00:00+01:00"}
    sid = admin.post("/api/sessions", json=s).json()["id"]
    b = {"start": "2026-12-14T12:00:00+01:00", "end": "2026-12-14T12:30:00+01:00"}
    assert admin.post(f"/api/sessions/{sid}/breaks", json=b).status_code == 201
    admin.put("/api/days/2026-12-15", json={"kind": "vacation"})
    admin.put("/api/days/2026-12-28", json={"kind": "vacation"})
    return admin


def test_report_content(worker):
    with get_sessionmaker()() as db:
        user = db.scalar(select(User))
        report = weekly.build(db, user, WEEK, MONDAY_7)
        facts = dict(report.facts)
        assert facts["Gearbeitet"] == "8:30 h / 32:00 h" and facts["Differenz"] == "-23:30 h"
        assert report.table[1] == ["Mo 14.12.", "8:30 h", "8:00 h", "Homeoffice"]
        assert report.table[2] == ["Di 15.12.", "0:00 h", "0:00 h", "Urlaub"]
        assert len(report.table) == 6  # header + Mon-Fri, empty weekend left out
        assert report.paragraphs == ["Demnächst: Urlaub (28.12.)"]
        user.locale = "en"
        assert weekly.build(db, user, WEEK, MONDAY_7).table[1][0] == "Mon 14 Dec"
        user.locale = "de"
        assert weekly.build(db, user, date(2026, 9, 7), MONDAY_7) is None  # nothing recorded back then


def test_schedule(worker, outbox):
    with get_sessionmaker()() as db:
        user = db.scalar(select(User))
        assert weekly.send_due(db, MONDAY_7) == 0  # opt-in
        weekly.enable(user, datetime(2026, 12, 21, 9, 0, tzinfo=UTC))
        db.commit()
        assert weekly.send_due(db, MONDAY_7) == 0  # turned on today: first report next Monday
        weekly.enable(user, datetime(2026, 12, 16, 9, 0, tzinfo=UTC))
        db.commit()
        assert weekly.send_due(db, datetime(2026, 12, 21, 5, 59, tzinfo=UTC)) == 0
        assert weekly.send_due(db, datetime(2026, 12, 23, 6, 1, tzinfo=UTC)) == 0  # too late
        assert weekly.send_due(db, MONDAY_7) == 1
        assert weekly.send_due(db, MONDAY_7) == 0  # only once
    assert outbox[0][0] == "admin@example.org" and "Woche 51" in outbox[0][1]["Subject"]


def test_failed_report_is_retried(worker, outbox, monkeypatch):
    from pendel import mail

    def refuse(msg, to):
        raise OSError("down")

    with get_sessionmaker()() as db:
        weekly.enable(db.scalar(select(User)), datetime(2026, 12, 16, 9, 0, tzinfo=UTC))
        db.commit()
        monkeypatch.setattr(mail, "_deliver", refuse)
        assert weekly.send_due(db, MONDAY_7) == 0
        monkeypatch.setattr(mail, "_deliver", lambda msg, to: outbox.append((to, msg)))
        assert weekly.send_due(db, MONDAY_7) == 0  # not right away …
        weekly._failed.clear()
        assert weekly.send_due(db, MONDAY_7) == 1  # … but later


def test_switch_and_send_now(worker, outbox):
    assert worker.patch("/api/me", json={"weekly_report": True}).json()["weekly_report"] is True
    r = worker.post("/api/me/weekly-report/send").json()
    assert r["ok"] or r["error"] == "nothing_to_report"
    assert worker.patch("/api/me", json={"weekly_report": False}).json()["weekly_report"] is False


def test_metrics_need_a_token(worker, configure):
    assert worker.get("/metrics").status_code == 404
    configure(METRICS_TOKEN="scrape-me")
    assert worker.get("/metrics").status_code == 401  # a browser login does not count
    assert worker.get("/metrics", headers={"Authorization": "Bearer nope"}).status_code == 401


def test_metrics(worker, configure, tmp_path):
    (tmp_path / "token").write_text("scrape-me\n")
    configure(METRICS_TOKEN_FILE=str(tmp_path / "token"))
    headers = {"Authorization": "Bearer scrape-me"}
    text = worker.get("/metrics", headers=headers).text
    assert 'pendel_users{state="active"} 1.0' in text and "pendel_database_size_bytes" in text
    assert "pendel_user_balance_seconds{" not in text and "Admin" not in text  # private by default
    worker.patch("/api/me", json={"share_metrics": True})
    text = worker.get("/metrics", headers=headers).text
    assert 'pendel_user_working{user="Admin",user_id="1"} 0.0' in text
    assert 'pendel_user_balance_seconds{user="Admin",user_id="1"}' in text
