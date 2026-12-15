"""Organization branding routes.

Signed-in users read only their own organization (name, short mark, logo), which
the user menu needs before any report role is granted. Administrators list, add,
edit and remove organizations and their logos under /api/settings/branding.
Branding is display only: it never grants access or changes report scope.
"""
from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from backend import branding
from backend.route_policy import request_email

logger = logging.getLogger(__name__)

user_router = APIRouter()
settings_router = APIRouter()

# The route policy middleware marks every response private/no-store; the server caches logo bytes instead.
_IMAGE_HEADERS = {"X-Content-Type-Options": "nosniff"}


class OrganizationBody(BaseModel):
    domain: str = Field(max_length=320)
    name: str = Field(max_length=200)
    monogram: str | None = Field(default=None, max_length=16)


def _refused(e: branding.BrandingRefusal) -> HTTPException:
    return HTTPException(status_code=400, detail=str(e))


def _unavailable(action: str, e: Exception) -> HTTPException:
    logger.warning("Organization branding %s failed (%s)", action, type(e).__name__)
    return HTTPException(status_code=503, detail=f"{action} failed: the app's settings table is not answering, so nothing was changed.")


def _logo_response(found: tuple[str, bytes] | None) -> Response:
    if not found:
        raise HTTPException(status_code=404, detail="No logo is set for this organization.")
    mime, data = found
    return Response(content=data, media_type=mime, headers=_IMAGE_HEADERS)


# ── Signed-in: own organization only ─────────────────────────────────────────

@user_router.get("/organization")
async def my_organization(request: Request):
    """The organization the caller's email domain shows as."""
    return await asyncio.to_thread(branding.organization_for_email, request_email(request))


@user_router.get("/organization/logo")
async def my_organization_logo(request: Request):
    domain = branding.normalize_domain(request_email(request))
    try:
        found = await asyncio.to_thread(branding.read_logo, domain)
    except Exception as e:  # display only
        logger.warning("Organization logo unavailable (%s)", type(e).__name__)
        found = None
    return _logo_response(found)


# ── Admin: Settings > Branding ───────────────────────────────────────────────

@settings_router.get("/branding")
async def list_organizations():
    try:
        rows = await asyncio.to_thread(branding.organizations, fresh=True)
    except HTTPException:
        raise
    except Exception as e:
        raise _unavailable("Reading organizations", e) from e
    return {"organizations": rows, "limits": {
        "max_organizations": branding.MAX_ORGANIZATIONS,
        "max_logo_bytes": branding.MAX_LOGO_BYTES,
        "logo_types": list(branding.LOGO_TYPES),
    }}


@settings_router.put("/branding/organizations")
async def save_organization(body: OrganizationBody, request: Request):
    try:
        return await asyncio.to_thread(
            branding.save_organization, body.domain, body.name, body.monogram, request_email(request)
        )
    except branding.BrandingRefusal as e:
        raise _refused(e) from e
    except HTTPException:
        raise
    except Exception as e:
        raise _unavailable("Saving the organization", e) from e


@settings_router.delete("/branding/organizations/{domain}")
async def delete_organization(domain: str):
    try:
        removed = await asyncio.to_thread(branding.delete_organization, domain)
    except branding.BrandingRefusal as e:
        raise _refused(e) from e
    except HTTPException:
        raise
    except Exception as e:
        raise _unavailable("Removing the organization", e) from e
    if not removed:
        raise HTTPException(status_code=404, detail="No saved organization uses this domain.")
    return {"removed": True}


@settings_router.get("/branding/organizations/{domain}/logo")
async def organization_logo(domain: str):
    try:
        found = await asyncio.to_thread(branding.read_logo, domain)
    except HTTPException:
        raise
    except Exception as e:
        raise _unavailable("Reading the logo", e) from e
    return _logo_response(found)


@settings_router.put("/branding/organizations/{domain}/logo")
async def upload_organization_logo(domain: str, request: Request):
    """The request body is the image itself (PNG, JPEG or WebP, up to 256 KB)."""
    too_large = HTTPException(status_code=413, detail=f"Choose an image no larger than {branding.MAX_LOGO_BYTES // 1024} KB.")
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > branding.MAX_LOGO_BYTES:
        raise too_large
    chunks, total = [], 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > branding.MAX_LOGO_BYTES:
            raise too_large
        chunks.append(chunk)
    data = b"".join(chunks)
    try:
        saved = await asyncio.to_thread(branding.save_logo, domain, data, request_email(request))
    except branding.BrandingRefusal as e:
        raise _refused(e) from e
    except HTTPException:
        raise
    except Exception as e:
        raise _unavailable("Saving the logo", e) from e
    if not saved:
        raise HTTPException(status_code=404, detail="Save the organization's name first, then upload its logo.")
    return {"saved": True}


@settings_router.delete("/branding/organizations/{domain}/logo")
async def delete_organization_logo(domain: str, request: Request):
    try:
        saved = await asyncio.to_thread(branding.save_logo, domain, None, request_email(request))
    except branding.BrandingRefusal as e:
        raise _refused(e) from e
    except HTTPException:
        raise
    except Exception as e:
        raise _unavailable("Removing the logo", e) from e
    if not saved:
        raise HTTPException(status_code=404, detail="No saved organization uses this domain.")
    return {"removed": True}
