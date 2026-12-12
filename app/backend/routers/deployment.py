"""Deployment path status (public) and support diagnostics (admin only)."""
from __future__ import annotations

import asyncio
import os

from fastapi import APIRouter, Depends

from backend import deployment_path
from backend.routers.user import require_admin

router = APIRouter()


@router.get("/deployment-path")
async def get_deployment_path():
    """Whether this install is on a supported path; safe for any app user."""
    info = await asyncio.to_thread(deployment_path.resolve)
    return {
        "path": info["path"],
        "supported": info["supported"],
        "message": info["message"],
        "release": info["release"],
    }


@router.get("/deployment-path/diagnostics", dependencies=[Depends(require_admin)])
async def get_deployment_diagnostics():
    """Deployment path, target, app commit, setup version and resource ownership."""
    from backend.db import get_catalog_schema_info
    from backend.routers.health import deployment_metadata

    info = await asyncio.to_thread(deployment_path.resolve, True)
    try:
        deployment = await deployment_metadata()
    except Exception:
        deployment = {}
    try:
        storage = await asyncio.to_thread(get_catalog_schema_info)
    except Exception:
        storage = {}
    return {
        **info,
        "app": {
            "name": os.getenv("DATABRICKS_APP_NAME", "") or None,
            "commit": deployment.get("commit_sha"),
            "deployed_at": deployment.get("deployed_at"),
            "deployment_source": deployment.get("source"),
        },
        "resources": {
            "app_service_principal": os.getenv("DATABRICKS_CLIENT_ID", "") or None,
            "warehouse_id": os.getenv("DATABRICKS_WAREHOUSE_ID", "") or None,
            "lakebase_endpoint": os.getenv("ENDPOINT_NAME", "") or None,
            "lakebase_database": os.getenv("PGDATABASE", "") or None,
            "storage": storage,
            "setup_job_id": os.getenv("COST_OBS_SETUP_JOB_ID", "") or None,
        },
    }
