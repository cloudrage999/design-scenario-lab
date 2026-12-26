"""Start-up of Scenario Lab: its tables (idempotent, like the platform's own modules), the executor loop, the retention sweep."""
from __future__ import annotations

import asyncio
import logging
import os
import re

from sqlalchemy import text

from . import api
from .executor import Executor

log = logging.getLogger(__name__)
_SCHEMA = os.path.join(os.path.dirname(__file__), "schema.sql")


async def setup(engine, audit_log) -> bool:
    try:
        sql = re.sub(r"--[^\n]*", "", open(_SCHEMA, encoding="utf-8").read())   # comments may hold a ";" (no strings do)
        async with engine.begin() as c:
            for stmt in (x.strip() for x in sql.split(";")):
                if stmt:
                    await c.execute(text(stmt))
        api.executor = Executor(engine, audit_log)
        api._audit = audit_log
        return True
    except Exception as e:  # noqa: BLE001 - the tab stays unavailable until this succeeds
        log.warning("Scenario Lab not ready yet: %s", e)
        return False


async def retry_until_ready(engine, audit_log, every: float = 10.0) -> None:
    while not await setup(engine, audit_log):
        await asyncio.sleep(every)


async def executor_loop() -> None:
    while api.executor is None:
        await asyncio.sleep(2)
    await api.executor.loop()


async def retention_loop() -> None:
    """Finished runs older than run_retention_days are deleted (with their steps), once an hour."""
    while True:
        await asyncio.sleep(3600)
        if api.executor is None:
            continue
        try:
            days = int((await api.executor.settings())["run_retention_days"])
            await api.executor.q("DELETE FROM scn_runs WHERE status IN ('passed', 'failed', 'error', 'cancelled', 'timed_out') "
                                 "AND finished_at < now() - make_interval(days => :d)", d=days)
        except Exception as e:  # noqa: BLE001
            log.warning("scenario run retention: %s", e)
