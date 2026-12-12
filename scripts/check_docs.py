#!/usr/bin/env python3
"""Check customer documentation links and v2 canonical-source invariants."""

from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]
ACTIVE = [
    ROOT / "README.md",
    ROOT / "app" / "frontend" / "README.md",
    *sorted((ROOT / "docs").glob("*.md")),
]
if (ROOT / "MIRROR_SYNC.md").is_file():
    ACTIVE.append(ROOT / "MIRROR_SYNC.md")
LINK = re.compile(r"!?\[[^\]]*]\(([^)]+)\)")


def _relative_target(raw: str) -> str | None:
    value = raw.strip().split(maxsplit=1)[0].strip("<>")
    if not value or value.startswith(("#", "http://", "https://", "mailto:")):
        return None
    return unquote(value.split("#", 1)[0])


def main() -> int:
    failures: list[str] = []
    for path in ACTIVE:
        text = path.read_text(encoding="utf-8")
        for match in LINK.finditer(text):
            target = _relative_target(match.group(1))
            if target and not (path.parent / target).resolve().exists():
                failures.append(f"{path.relative_to(ROOT)}: missing link target {target}")

    canonical = ROOT / "docs" / "DEPLOYMENT_V2.1.md"
    if not canonical.is_file():
        failures.append("canonical deployment guide is missing")
    for stale in (
        ROOT / "docs" / "deployment-guide.md",
        ROOT / "docs" / "DEPLOYMENT_PLAN.md",
    ):
        if stale.exists():
            failures.append(f"stale deployment guide exists: {stale.relative_to(ROOT)}")

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    # The bundle is the only supported first install. Deploy from Git is
    # supported only for pulling updates into a bundle-installed app, so it may
    # appear only inside the "Receiving updates from Git" section.
    for phrase in ("Deploy to Databricks", "Import from Git", "apps/install"):
        if phrase.lower() in readme.lower():
            failures.append(f"README contains unsupported deployment claim: {phrase}")
    update_heading = "### Receiving updates from Git"
    outside_update_section = readme
    if update_heading in readme:
        before, _, rest = readme.partition(update_heading)
        next_heading = re.search(r"^#{1,3} ", rest, flags=re.MULTILINE)
        outside_update_section = before + (rest[next_heading.start():] if next_heading else "")
    if "deploy from git" in outside_update_section.lower():
        failures.append(
            "README mentions Deploy from Git outside the update section: Deploy from Git"
        )

    architecture = (ROOT / "docs" / "cost-obs-architecture-v2.md").read_text(encoding="utf-8")
    architecture_lower = architecture.lower()
    for required in (
        "FastAPI (2 workers)",
        "25+",
        "`on` (customer default)",
        "`shadow`",
        "`off`",
        "source-label filter",
        "signed-in user",
    ):
        if required.lower() not in architecture_lower:
            failures.append(f"architecture is missing required fact: {required}")

    if failures:
        raise SystemExit("\n".join(failures))
    print(f"Documentation checks passed ({len(ACTIVE)} files).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
