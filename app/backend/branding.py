"""Organization branding: the name, short mark and logo each email domain shows as.

Nothing customer-specific ships in this repository. Databricks is the only
built-in organization; administrators add their own email domains in
Settings > Branding, and people from an unknown domain show with an initials
badge. The same approach as Player Insights Agent.

Profiles live in a Unity Catalog config table next to the other app settings,
so every Deploy from Git keeps them (not every deployment has the Lakebase
app_config table; see usage_tracking.read_switch). Logos are PNG, JPEG or WebP
up to 256 KB, checked by their bytes, never SVG: an SVG is a document that can
carry script, and these images are shown to every signed-in user.
"""
from __future__ import annotations

import base64
import logging
import re
import threading
import time
from typing import Any

logger = logging.getLogger(__name__)

TABLE = "app_branding_organizations"
MAX_ORGANIZATIONS = 40
MAX_LOGO_BYTES = 256 * 1024
LOGO_TYPES = ("image/png", "image/jpeg", "image/webp")
_CACHE_SECONDS = 15.0

BUILT_IN = {"databricks.com": {"name": "Databricks", "monogram": "DB"}}


class BrandingRefusal(ValueError):
    """A value an administrator sent that cannot be stored; the message says why."""


# ── Validation (same rules as PIA's organization contract) ───────────────────

def normalize_domain(value: Any) -> str:
    """An email domain, or the domain part of an email address; '' when invalid."""
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if "@" in text:
        text = text.rsplit("@", 1)[1]
    domain = text.lower().strip(".")
    if not domain or len(domain) > 253 or "." not in domain or re.search(r"[^a-z0-9.-]", domain):
        return ""
    return domain


def _has_control_or_markup(value: str) -> bool:
    return any(ord(ch) <= 0x1F or ord(ch) == 0x7F or ch in "<>" for ch in value)


def normalize_name(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    name = re.sub(r"\s+", " ", value).strip()
    return name if 0 < len(name) <= 120 and not _has_control_or_markup(name) else ""


def normalize_monogram(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    mark = value.strip().upper()
    ok = 0 < len(mark) <= 4 and not re.search(r"\s", mark) and not _has_control_or_markup(mark)
    return mark if ok else ""


def monogram_for_domain(domain: str) -> str:
    """Two characters from the domain's main label, e.g. example.com -> EX."""
    parts = [p for p in normalize_domain(domain).split(".") if p]
    label = parts[-2] if len(parts) > 1 else (parts[0] if parts else "")
    letters = re.findall(r"[a-z0-9]", label, re.I)
    tld = parts[-1][:1] if parts else ""
    return f"{letters[0] if letters else 'E'}{letters[1] if len(letters) > 1 else (tld or 'X')}"[:4].upper()


def logo_type(data: bytes) -> str:
    """The image's real type from its first bytes, or a refusal saying what is accepted."""
    if not data:
        raise BrandingRefusal("Choose an image file.")
    if len(data) > MAX_LOGO_BYTES:
        raise BrandingRefusal(f"Choose an image no larger than {MAX_LOGO_BYTES // 1024} KB.")
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    raise BrandingRefusal("Use a PNG, JPEG or WebP image. SVG is not accepted.")


# ── Storage ───────────────────────────────────────────────────────────────────

_lock = threading.Lock()
# rows: last good read; failed_at: last failed read (served as a fallback for the same window);
# generation: bumped by every write so a read that started before it never caches older rows.
_cache: dict[str, Any] = {"at": 0.0, "rows": None, "failed_at": 0.0, "error": None, "generation": 0}
# Logo bytes by domain, keyed with logo_version. Responses are private/no-store (route policy
# middleware), so the server keeps logos in memory instead of re-reading the warehouse per request.
_logos: dict[str, tuple[int | None, tuple[str, bytes] | None, float]] = {}


def _table() -> str:
    from backend.routers.settings import _config_table

    return _config_table(TABLE)


def _ensure_table() -> None:
    # _ensure_config_table memoizes by DDL, which includes the full table name, so a catalog
    # or schema change creates the table in the new location.
    from backend.routers.settings import _ensure_config_table

    _ensure_config_table(
        f"CREATE TABLE IF NOT EXISTS {_table()} ("
        "domain STRING NOT NULL, name STRING NOT NULL, monogram STRING NOT NULL, "
        "logo_mime STRING, logo_data STRING, logo_updated_at TIMESTAMP, "
        "updated_by STRING, updated_at TIMESTAMP) USING DELTA"
    )


def _missing(e: Exception) -> bool:
    from backend.routers.user import _permission_store_missing

    return _permission_store_missing(e)


def _epoch_ms(value: Any) -> int | None:
    if value is None or value == "":
        return None
    if hasattr(value, "timestamp"):
        return int(value.timestamp() * 1000)
    try:
        from datetime import datetime

        return int(datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp() * 1000)
    except ValueError:
        return None


def forget_cache() -> None:
    with _lock:
        _cache.update(at=0.0, rows=None, failed_at=0.0, error=None, generation=_cache["generation"] + 1)
        _logos.clear()


def stored_organizations(*, fresh: bool = False) -> list[dict[str, Any]]:
    """Admin-added profiles without logo bytes, at most 15 s old. Raises when unreadable.

    A failed read is remembered for the same 15 s so a warehouse outage is not queried on
    every request; ``fresh`` (admin reads and writes) always goes to the table.
    """
    now = time.monotonic()
    with _lock:
        if not fresh and _cache["rows"] is not None and now - _cache["at"] < _CACHE_SECONDS:
            return list(_cache["rows"])
        if not fresh and _cache["error"] is not None and now - _cache["failed_at"] < _CACHE_SECONDS:
            raise _cache["error"]
        generation = _cache["generation"]
    from backend.db import execute_query

    try:
        rows = execute_query(
            f"SELECT domain, name, monogram, logo_updated_at, updated_by, updated_at FROM {_table()} ORDER BY domain",
            None,
            no_cache=True,
        )
    except Exception as e:
        if not _missing(e):
            with _lock:
                if generation == _cache["generation"]:
                    _cache.update(failed_at=time.monotonic(), error=e)
            raise
        rows = []
    out = []
    for row in rows:
        domain = normalize_domain(row.get("domain"))
        name = normalize_name(row.get("name"))
        mark = normalize_monogram(row.get("monogram"))
        if not (domain and name and mark):
            continue
        out.append({
            "domain": domain,
            "name": name,
            "monogram": mark,
            "logo_version": _epoch_ms(row.get("logo_updated_at")),
            "updated_by": str(row.get("updated_by") or ""),
            "updated_at": str(row.get("updated_at") or ""),
        })
    with _lock:
        # A read that started before a save must not cache what the save replaced.
        if generation == _cache["generation"]:
            _cache.update(at=time.monotonic(), rows=out, failed_at=0.0, error=None)
    return list(out)


def organizations(*, fresh: bool = False) -> list[dict[str, Any]]:
    """Built-in Databricks plus admin profiles. An admin row for databricks.com overrides the built-in
    and is an ordinary admin row (editable, with a logo); removing it restores the built-in."""
    stored = stored_organizations(fresh=fresh)
    by_domain = {row["domain"]: {**row, "source": "admin", "built_in_default": row["domain"] in BUILT_IN}
                 for row in stored}
    for domain, base in BUILT_IN.items():
        by_domain.setdefault(domain, {"domain": domain, **base, "logo_version": None, "updated_by": "",
                                      "updated_at": "", "source": "built-in", "built_in_default": True})
    return [by_domain[d] for d in sorted(by_domain)]


def organization_for_email(email: str) -> dict[str, Any]:
    """What an email shows as. Unknown domains get an initials badge, never another organization's logo."""
    domain = normalize_domain(email)
    try:
        known = {row["domain"]: row for row in organizations()}
    except Exception as e:  # display only: never fail a request over branding
        logger.debug("Organization branding unavailable (%s)", type(e).__name__)
        known = {d: {"domain": d, **b, "logo_version": None, "source": "built-in"} for d, b in BUILT_IN.items()}
    match = known.get(domain)
    if match:
        return {k: match.get(k) for k in ("domain", "name", "monogram", "logo_version", "source")}
    return {"domain": domain, "name": domain or "Unknown organization",
            "monogram": monogram_for_domain(domain) if domain else "?", "logo_version": None, "source": "unknown"}


def _stored_domains() -> set[str]:
    return {r["domain"] for r in stored_organizations(fresh=True)}


def save_organization(domain: Any, name: Any, monogram: Any, actor: str) -> dict[str, Any]:
    clean_domain = normalize_domain(domain)
    if not clean_domain:
        raise BrandingRefusal("Enter an email domain such as example.com. Letters, digits, dots and hyphens only.")
    clean_name = normalize_name(name)
    if not clean_name:
        raise BrandingRefusal("Enter an organization name of up to 120 characters, without angle brackets.")
    supplied = monogram.strip() if isinstance(monogram, str) else ""
    clean_mark = normalize_monogram(supplied or BUILT_IN.get(clean_domain, {}).get("monogram") or monogram_for_domain(clean_domain))
    if not clean_mark:
        raise BrandingRefusal("The short mark is 1 to 4 characters with no spaces.")
    _ensure_table()
    existing = _stored_domains()
    if clean_domain not in existing and len(existing) >= MAX_ORGANIZATIONS:
        raise BrandingRefusal(f"At most {MAX_ORGANIZATIONS} organizations are supported. Remove one first.")
    from backend.db import execute_write

    execute_write(
        f"MERGE INTO {_table()} t USING (SELECT :domain AS domain) s ON t.domain = s.domain "
        "WHEN MATCHED THEN UPDATE SET name = :name, monogram = :mark, updated_by = :actor, updated_at = current_timestamp() "
        "WHEN NOT MATCHED THEN INSERT (domain, name, monogram, updated_by, updated_at) "
        "VALUES (:domain, :name, :mark, :actor, current_timestamp())",
        {"domain": clean_domain, "name": clean_name, "mark": clean_mark, "actor": actor},
    )
    forget_cache()
    logger.info("Organization branding saved for %s by an admin", clean_domain)
    saved = {"domain": clean_domain, "name": clean_name, "monogram": clean_mark, "logo_version": None,
             "updated_by": actor, "updated_at": "", "source": "admin", "built_in_default": clean_domain in BUILT_IN}
    try:  # the stored row (with its logo version) when the re-read answers; the write already succeeded
        return next((r for r in organizations(fresh=True) if r["domain"] == clean_domain), saved)
    except Exception:
        return saved


def delete_organization(domain: Any) -> bool:
    """Remove an admin row. False when the domain was never saved (or another admin removed it)."""
    clean_domain = normalize_domain(domain)
    if not clean_domain:
        raise BrandingRefusal("Enter an email domain such as example.com.")
    if clean_domain not in _stored_domains():
        return False
    from backend.db import execute_write

    execute_write(f"DELETE FROM {_table()} WHERE domain = :domain", {"domain": clean_domain})
    forget_cache()
    return True


def save_logo(domain: Any, data: bytes | None, actor: str) -> bool:
    """Store (or clear, with None) the logo of a domain an administrator already named. False when unnamed."""
    clean_domain = normalize_domain(domain)
    if not clean_domain:
        raise BrandingRefusal("Enter an email domain such as example.com.")
    mime = logo_type(data) if data is not None else None
    if clean_domain not in _stored_domains():
        return False
    from backend.db import execute_write

    if mime is None:
        execute_write(
            f"UPDATE {_table()} SET logo_mime = NULL, logo_data = NULL, logo_updated_at = NULL, "
            "updated_by = :actor, updated_at = current_timestamp() WHERE domain = :domain",
            {"actor": actor, "domain": clean_domain},
        )
    else:
        execute_write(
            f"UPDATE {_table()} SET logo_mime = :mime, logo_data = :data, logo_updated_at = current_timestamp(), "
            "updated_by = :actor, updated_at = current_timestamp() WHERE domain = :domain",
            {"mime": mime, "data": base64.b64encode(data).decode(), "actor": actor, "domain": clean_domain},
        )
    forget_cache()
    return True


def _read_logo_row(domain: str) -> tuple[str, bytes] | None:
    from backend.db import execute_query

    try:
        rows = execute_query(
            f"SELECT logo_mime, logo_data FROM {_table()} WHERE domain = :domain LIMIT 1",
            {"domain": domain},
            no_cache=True,
        )
    except Exception as e:
        if _missing(e):
            return None
        raise
    if not rows or rows[0].get("logo_mime") not in LOGO_TYPES or not rows[0].get("logo_data"):
        return None
    try:
        return rows[0]["logo_mime"], base64.b64decode(rows[0]["logo_data"])
    except (ValueError, TypeError):
        return None


def read_logo(domain: Any) -> tuple[str, bytes] | None:
    """The logo for a domain, served from memory while its logo_version is unchanged."""
    clean_domain = normalize_domain(domain)
    if not clean_domain:
        return None
    version = next((r["logo_version"] for r in stored_organizations() if r["domain"] == clean_domain), None)
    if version is None:
        return None
    now = time.monotonic()
    with _lock:
        cached = _logos.get(clean_domain)
        if cached and cached[0] == version and now - cached[2] < 3600:
            return cached[1]
        generation = _cache["generation"]
    found = _read_logo_row(clean_domain)
    with _lock:
        if generation == _cache["generation"]:
            _logos[clean_domain] = (version, found, time.monotonic())
    return found
