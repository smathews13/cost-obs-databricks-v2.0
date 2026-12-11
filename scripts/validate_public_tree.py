#!/usr/bin/env python3
"""Validate the exact derived public tree before publication."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

TEXT_SUFFIXES = {
    ".css",
    ".env",
    ".html",
    ".js",
    ".json",
    ".md",
    ".py",
    ".sh",
    ".toml",
    ".ts",
    ".tsx",
    ".txt",
    ".yaml",
    ".yml",
}
SECRET_PATTERNS = {
    "Databricks token": re.compile(r"\bdapi[a-zA-Z0-9]{20,}\b"),
    "GitHub token": re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
    "AWS access key": re.compile(r"\bAKIA[A-Z0-9]{16}\b"),
    "private key": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
}
INTERNAL_MARKERS = (
    "/Users/" "sam.mathews/",
    "sam-" "mathews_data",
    "cmeg" "demos_catalog",
)
FORBIDDEN_PATHS = (
    ".git",
    "app/backend/routers/budget.py",
    "app/frontend/public/brand/domain-icons",
    "app/frontend/src/components/BudgetView.tsx",
    "app/frontend/src/components/ForecastingView.tsx",
    "app/static/brand/domain-icons",
    "app_config.json",
    "dba_deploy.sh",
    "notebooks",
    "sync-mirror-v2.sh",
    "sync-mirror.sh",
)
REQUIRED_PATHS = (
    ".python-version",
    "app/frontend/bun.lock",
    "app/frontend/package.json",
    "app/static/index.html",
    "bundle/targets/fresh.yml",
    "bundle/targets/upgrade.yml",
    "mirror/derive-public-tree.sh",
    "mirror/publish-exclude.txt",
    "pyproject.toml",
    "scripts/release-check.sh",
    "scripts/run_with_timeout.py",
    "scripts/validate-public-stage.sh",
    "scripts/validate_public_tree.py",
    "uv.lock",
)
PUBLIC_TARGETS = {"fresh.yml", "upgrade.yml"}


def _text_files(root: Path):
    for path in root.rglob("*"):
        if not path.is_file() or ".git" in path.parts:
            continue
        if path.suffix.lower() in TEXT_SUFFIXES or path.name.startswith(".env"):
            yield path


def _check_paths(root: Path) -> list[str]:
    errors = [
        f"{relative}: internal path survived publication"
        for relative in FORBIDDEN_PATHS
        if (root / relative).exists()
    ]
    errors.extend(
        f"{relative}: required public release file is missing"
        for relative in REQUIRED_PATHS
        if not (root / relative).is_file()
    )
    targets = root / "bundle" / "targets"
    if targets.is_dir():
        unexpected = sorted({path.name for path in targets.glob("*.yml")} - PUBLIC_TARGETS)
        errors.extend(f"bundle/targets/{name}: internal target survived publication" for name in unexpected)
    return errors


def _scan_content(root: Path) -> list[str]:
    errors: list[str] = []
    for path in _text_files(root):
        relative = path.relative_to(root)
        text = path.read_text(encoding="utf-8", errors="ignore")
        for marker in INTERNAL_MARKERS:
            if marker.lower() in text.lower():
                errors.append(f"{relative}: internal marker {marker!r}")
        for label, pattern in SECRET_PATTERNS.items():
            if pattern.search(text):
                errors.append(f"{relative}: credential-shaped {label}")
    return errors


def _check_manifest(root: Path) -> list[str]:
    manifest = root / "app" / "app.yaml"
    if not manifest.is_file():
        return ["app/app.yaml: deployable public app manifest is missing"]
    text = manifest.read_text(encoding="utf-8")
    if "uvicorn" not in text or "backend.app:app" not in text:
        return ["app/app.yaml: expected backend.app:app production command"]
    return []


def _check_publish_dependencies(root: Path) -> list[str]:
    lock = root / "uv.lock"
    if not lock.is_file():
        return []  # Reported by _check_paths.
    if "pypi-proxy.dev.databricks.com" in lock.read_text(encoding="utf-8"):
        return ["uv.lock: regenerate against public PyPI before publication"]
    return []


def validate_public_tree(root: Path, *, for_publication: bool = False) -> list[str]:
    root = root.resolve()
    errors = _check_paths(root) + _scan_content(root) + _check_manifest(root)
    if for_publication:
        errors.extend(_check_publish_dependencies(root))
    return errors


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("--for-publication", action="store_true")
    args = parser.parse_args()
    errors = validate_public_tree(args.root, for_publication=args.for_publication)
    if errors:
        for error in errors:
            print(f"[ERROR] {error}", file=sys.stderr)
        return 1
    print("[OK] Public tree policy, release tooling, identifiers, and manifest are valid.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
