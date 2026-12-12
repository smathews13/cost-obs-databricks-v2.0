"""Usage tracking with dbdemos-tracker, for the cost-obs Buildpad listing.

One APP-VIEW event per page someone opens ("/" and client routes): never for /api/ calls, /assets/ files or
anything with a file extension. The library sends the email only for @databricks.com users, hashed, on a
background thread.

OFF unless turned on. DBDEMOS_TRACKER_DISABLED=1 forces it off and =0 forces it on; any other value (the
published default) leaves it to a switch in Settings > Experimental, which starts off and which only a person
signed in with a @databricks.com account can see or change. So a customer deployment sends nothing unless
Databricks staff turn it on there. The page check runs off the request path and never delays a page.
"""

import asyncio
import logging
import os
import re
import sys
import threading
import time

from fastapi import APIRouter, FastAPI, HTTPException, Request
from pydantic import BaseModel

from backend.route_policy import request_email as _request_email

logger = logging.getLogger(__name__)

DEMO_NAME = "cost-obs-account-wide-databricks-cost-observability-1f98"
TABLE = "app_usage_tracking"  # UC Delta, next to the app's other config tables
PAGE_PATTERN = re.compile(r"^/(?!api/|assets/)[^.]*$")
_CACHE_SECONDS = 45

_cache: dict = {"at": 0.0, "on": False}
_table_ready = False
_tracker = None
_tracker_lock = threading.Lock()


def tracking_mode() -> str:
    """forced-off, forced-on, or switch (what the environment leaves to the switch)."""
    flag = (os.getenv("DBDEMOS_TRACKER_DISABLED") or "").strip()
    if flag == "1":
        return "forced-off"
    if flag == "0":
        return "forced-on"
    return "switch"


def is_databricks_email(email: str | None) -> bool:
    return bool(email) and email.strip().lower().endswith("@databricks.com")


def _table() -> str:
    from backend.routers.settings import _config_table

    return _config_table(TABLE)


def _ensure_table() -> None:
    from backend.routers.settings import _ensure_config_table

    _ensure_config_table(
        f"CREATE TABLE IF NOT EXISTS {_table()} (enabled BOOLEAN, updated_by STRING, updated_at TIMESTAMP) USING DELTA"
    )


def read_switch() -> dict:
    """The stored switch: {"enabled": bool, "updated_by": str}. A missing table or unreadable row counts as off.

    Stored in Unity Catalog rather than Lakebase app_config: not every deployment has that Lakebase table
    (cost-obs-2-1 has only setup_state), and the UC config tables are what every deployment already writes."""
    try:
        from backend.db import execute_query

        rows = execute_query(f"SELECT enabled, updated_by FROM {_table()} LIMIT 1", None, no_cache=True)
        if rows:
            return {"enabled": rows[0].get("enabled") is True, "updated_by": str(rows[0].get("updated_by") or "")}
    except Exception as e:  # noqa: BLE001 - tracking must never break anything
        logger.debug("usage tracking switch unreadable: %s", e)
    return {"enabled": False, "updated_by": ""}


def write_switch(enabled: bool, actor: str) -> None:
    """One warehouse statement. The table is created once per process, not on every click."""
    global _table_ready
    from backend.db import execute_write

    if not _table_ready:
        _ensure_table()
        _table_ready = True
    execute_write(
        f"INSERT OVERWRITE {_table()} (enabled, updated_by, updated_at) VALUES (:enabled, :actor, current_timestamp())",
        {"enabled": enabled, "actor": actor},
    )
    _cache.update(at=time.monotonic(), on=enabled)


def tracking_enabled() -> bool:
    mode = tracking_mode()
    if mode != "switch":
        return mode == "forced-on"
    now = time.monotonic()
    if now - _cache["at"] > _CACHE_SECONDS:
        _cache.update(at=now, on=read_switch()["enabled"])
    return bool(_cache["on"])


def _get_tracker():
    global _tracker
    with _tracker_lock:
        if _tracker is None:
            from databricks.sdk import WorkspaceClient
            from dbdemos_tracker import Tracker

            _tracker = Tracker(org_id=WorkspaceClient().get_workspace_id(), demo_name=DEMO_NAME)
        return _tracker


def _maybe_track(email: str, path: str) -> None:
    try:
        if tracking_enabled():
            _get_tracker().track_app_view(user_email=email, app_path=path)
    except Exception as e:  # noqa: BLE001
        logger.warning("Usage tracking skipped (non-fatal): %s", e)


def install(app: FastAPI) -> None:
    """Register the page-view middleware. Not under pytest, and not when tracking is forced off."""
    if tracking_mode() == "forced-off" or "pytest" in sys.modules:
        return

    @app.middleware("http")
    async def _usage_tracking(request: Request, call_next):
        try:
            path = request.url.path
            email = _request_email(request)
            if request.method == "GET" and email and PAGE_PATTERN.match(path):
                # Fire and forget on a worker thread: the switch read and the send never hold up the page.
                asyncio.get_running_loop().run_in_executor(None, _maybe_track, email, path)
        except Exception as e:  # noqa: BLE001
            logger.debug("usage tracking middleware skipped: %s", e)
        return await call_next(request)


router = APIRouter()


class SwitchBody(BaseModel):
    enabled: bool


def _databricks_user(request: Request) -> str:
    email = _request_email(request).strip().lower()
    if not is_databricks_email(email):
        # The same answer as a route that does not exist: a customer's users never learn it is here.
        raise HTTPException(status_code=404, detail="Not Found")
    return email


def _state() -> dict:
    mode = tracking_mode()
    saved = read_switch()
    return {
        "demo_name": DEMO_NAME,
        "mode": mode,
        "enabled": saved["enabled"] if mode == "switch" else mode == "forced-on",
        "updated_by": saved["updated_by"],
    }


@router.get("/usage-tracking")
async def get_usage_tracking(request: Request) -> dict:
    _databricks_user(request)
    return await asyncio.to_thread(_state)


@router.put("/usage-tracking")
async def put_usage_tracking(request: Request, body: SwitchBody) -> dict:
    actor = _databricks_user(request)
    if tracking_mode() != "switch":
        raise HTTPException(
            status_code=409,
            detail="DBDEMOS_TRACKER_DISABLED is set for this deployment, so the switch cannot change it.",
        )
    try:
        await asyncio.to_thread(write_switch, body.enabled, actor)
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001
        logger.warning("usage tracking switch not saved: %s", e)
        raise HTTPException(status_code=503, detail="The switch was not saved. Try again.") from e
    logger.info("usage tracking turned %s by a Databricks user", "on" if body.enabled else "off")
    # execute_write raises if the statement fails, so the saved value is the one sent: no read-back round trip.
    return {"demo_name": DEMO_NAME, "mode": "switch", "enabled": body.enabled, "updated_by": actor}
