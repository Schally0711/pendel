"""Periodic background work inside the server process (weekly reports, clean-up)."""

import asyncio
import logging
from datetime import timedelta

from fastapi.concurrency import run_in_threadpool
from sqlalchemy import select

from . import weekly
from .db import get_sessionmaker
from .models import User, utcnow

log = logging.getLogger("uvicorn.error")
START_DELAY = 30
INTERVAL = 10 * 60
UNCONFIRMED_KEPT = timedelta(days=7)


def drop_unconfirmed(db) -> None:
    """Forget self-registrations whose e-mail address was never confirmed."""
    old = select(User).where(
        User.pending, User.confirm_token_hash.is_not(None), User.created_at < utcnow() - UNCONFIRMED_KEPT
    )
    for user in db.scalars(old).all():
        db.delete(user)
    db.commit()


def run_once() -> None:
    with get_sessionmaker()() as db:
        drop_unconfirmed(db)
        weekly.send_due(db)


async def loop() -> None:
    await asyncio.sleep(START_DELAY)
    while True:
        try:
            await run_in_threadpool(run_once)
        except Exception:
            log.exception("Background job failed")
        await asyncio.sleep(INTERVAL)
