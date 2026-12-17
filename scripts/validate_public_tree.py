#!/usr/bin/env python3
"""Validate the exact derived public tree before publication."""

from __future__ import annotations

import argparse
import json
import re
import sys
import tomllib
from pathlib import Path
from urllib.parse import urlsplit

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
    # Keep the scanner from matching its own source, including after formatting.
    "".join(("/Users/", "sam.mathews/")),
    "".join(("sam-", "mathews_data")),
    "".join(("cmeg", "demos_catalog")),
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
    "app/frontend/bunfig.toml",
    "app/frontend/package.json",
    "app/requirements.txt",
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
PUBLIC_NPM = "https://registry.npmjs.org/"
PUBLIC_PYPI = "https://pypi.org/simple"
NPM_ID = re.compile(r"((?:@[a-z0-9_.-]+/)?[a-z0-9_.-]+)@(\d[0-9A-Za-z.+-]*)")
NPM_ALIAS = re.compile(r"npm:(?:@[a-z0-9_.-]+/)?[a-z0-9_.-]+@(.+)")
NPM_SPEC = re.compile(r"[0-9~^<>=*][0-9A-Za-z.~^<>=*|+ -]*")
PINNED_RUNTIME = re.compile(
    r"[A-Za-z0-9_.-]+(?:\[[A-Za-z0-9_,.-]+\])?==[A-Za-z0-9_.!+-]+(?: ; [^@/\\]+)?"
)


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
    # Every notebook a public bundle job runs must ship (an unanchored "notebooks"
    # exclude once dropped setup/notebooks while the jobs still pointed at it).
    for bundle_file in sorted((root / "bundle").rglob("*.yml")):
        for match in re.finditer(r"\$\{workspace\.root_path\}/files/(\S+)", bundle_file.read_text()):
            relative = match.group(1).strip("'\"")
            if not any((root / candidate).is_file() for candidate in (relative, relative + ".py")):
                errors.append(
                    f"{bundle_file.relative_to(root)}: job file {relative} is missing from the public tree"
                )
    targets = root / "bundle" / "targets"
    if targets.is_dir():
        unexpected = sorted({path.name for path in targets.glob("*.yml")} - PUBLIC_TARGETS)
        errors.extend(
            f"bundle/targets/{name}: internal target survived publication" for name in unexpected
        )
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


def _check_npm_specs(metadata: dict, label: str, *, locked_package: bool = False) -> None:
    for field in (
        "dependencies",
        "devDependencies",
        "peerDependencies",
        "optionalDependencies",
        "overrides",
        "resolutions",
    ):
        for name, spec in metadata.get(field, {}).items():
            if isinstance(spec, str):
                if NPM_SPEC.fullmatch(spec):
                    continue
                # Optional peers can alias a public npm package (e.g. TypeScript's
                # native preview). Neither the alias target nor its range may be a URL.
                if (
                    locked_package
                    and field == "peerDependencies"
                    and name in metadata.get("optionalPeers", [])
                ):
                    alias = NPM_ALIAS.fullmatch(spec)
                    if alias and NPM_SPEC.fullmatch(alias[1]):
                        continue
            raise ValueError(f"{label}: non-registry dependency {name}")


def _check_npm_sources(frontend: Path) -> None:
    with (frontend / "bunfig.toml").open("rb") as f:
        if tomllib.load(f) != {"install": {"registry": PUBLIC_NPM}}:
            raise ValueError("app/frontend/bunfig.toml: expected the public npm registry")
    manifest = json.loads((frontend / "package.json").read_text(encoding="utf-8"))
    if any(
        manifest.get(key) for key in ("workspaces", "trustedDependencies", "patchedDependencies")
    ):
        raise ValueError(
            "app/frontend/package.json: unreviewed workspace, patch, or lifecycle configuration"
        )
    _check_npm_specs(manifest, "app/frontend/package.json")

    text = (frontend / "bun.lock").read_text(encoding="utf-8")
    # Bun allows trailing commas; preserve commas inside quoted strings.
    locked = json.loads(re.sub(r'("(?:\\.|[^"\\])*")|,(?=\s*[}\]])', lambda m: m[1] or "", text))
    if (
        set(locked) != {"lockfileVersion", "configVersion", "workspaces", "packages"}
        or set(locked["workspaces"]) != {""}
        or not locked["packages"]
    ):
        raise ValueError("app/frontend/bun.lock: missing packages or unreviewed lock configuration")
    _check_npm_specs(locked["workspaces"][""], "app/frontend/bun.lock")
    for key, entry in locked["packages"].items():
        match = NPM_ID.fullmatch(entry[0]) if len(entry) == 4 else None
        if not match or not re.fullmatch(r"sha512-[A-Za-z0-9+/]{86}==", entry[-1]):
            raise ValueError(f"app/frontend/bun.lock: non-registry or unhashed package {key}")
        name, version = match.groups()
        tarball = f"{PUBLIC_NPM}{name}/-/{name.rsplit('/', 1)[-1]}-{version}.tgz"
        if entry[1] not in ("", tarball):
            raise ValueError(f"app/frontend/bun.lock: non-public registry for {key}")
        _check_npm_specs(entry[2], f"app/frontend/bun.lock ({key})", locked_package=True)


def _check_python_sources(root: Path) -> None:
    with (root / "pyproject.toml").open("rb") as f:
        project = tomllib.load(f)
    if project.get("tool", {}).get("uv") or project.get("build-system"):
        raise ValueError("pyproject.toml: unreviewed Python source or build configuration")
    metadata = project["project"]
    for specs in (
        metadata.get("dependencies", []),
        *metadata.get("optional-dependencies", {}).values(),
        *project.get("dependency-groups", {}).values(),
    ):
        for spec in specs:
            if not isinstance(spec, str) or not re.fullmatch(
                r"[A-Za-z0-9_.-]+(?:\[[A-Za-z0-9_,.-]+\])?(?:[<>=!~;][^@/\\]*)?", spec
            ):
                raise ValueError("pyproject.toml: non-registry Python dependency")

    with (root / "uv.lock").open("rb") as f:
        packages = tomllib.load(f)["package"]
    if not packages:
        raise ValueError("uv.lock: missing packages")
    for package in packages:
        name, source = package["name"], package["source"]
        if name == metadata["name"] and source == {"virtual": "."}:
            continue
        if source != {"registry": PUBLIC_PYPI}:
            raise ValueError(f"uv.lock: non-public registry for {name}")
        files = [*package.get("wheels", []), *([package["sdist"]] if "sdist" in package else [])]
        if not files:
            raise ValueError(f"uv.lock: missing package artifacts for {name}")
        for file in files:
            url = urlsplit(file["url"])
            if (
                url.scheme != "https"
                or url.netloc != "files.pythonhosted.org"
                or not url.path.startswith("/packages/")
                or url.query
                or url.fragment
                or not re.fullmatch(r"sha256:[0-9a-f]{64}", file["hash"])
            ):
                raise ValueError(f"uv.lock: non-public or unhashed artifact for {name}")

    requirements = (root / "app" / "requirements.txt").read_text(encoding="utf-8").splitlines()
    pins = [
        line.strip() for line in requirements if line.strip() and not line.lstrip().startswith("#")
    ]
    if not pins or any(not PINNED_RUNTIME.fullmatch(pin) for pin in pins):
        raise ValueError(
            "app/requirements.txt: only pinned public registry requirements are permitted"
        )


def check_publish_dependencies(root: Path) -> list[str]:
    frontend = root / "app" / "frontend"
    try:
        for folder in (root, root / "app", frontend):
            for name in (".npmrc", ".yarnrc", ".yarnrc.yml", "uv.toml", "pip.conf", "bunfig.toml"):
                if (folder != frontend or name != "bunfig.toml") and (folder / name).exists():
                    raise ValueError(f"unreviewed registry configuration: {name}")
        _check_python_sources(root)
        _check_npm_sources(frontend)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        return [f"Package source validation: {error}"]
    return []


def validate_public_tree(root: Path, *, for_publication: bool = False) -> list[str]:
    root = root.resolve()
    errors = _check_paths(root) + _scan_content(root) + _check_manifest(root)
    if for_publication:
        errors.extend(check_publish_dependencies(root))
    return errors


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--for-publication", action="store_true")
    mode.add_argument("--dependencies-only", action="store_true")
    args = parser.parse_args()
    if args.dependencies_only:
        errors = check_publish_dependencies(args.root)
    else:
        errors = validate_public_tree(args.root, for_publication=args.for_publication)
    if errors:
        for error in errors:
            print(f"[ERROR] {error}", file=sys.stderr)
        return 1
    if args.dependencies_only:
        print("[OK] Dependency manifests and locks use public registries and hashed artifacts.")
    else:
        print("[OK] Public tree policy, release tooling, identifiers, and manifest are valid.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
