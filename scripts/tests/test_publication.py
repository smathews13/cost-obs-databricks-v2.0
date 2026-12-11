from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from scripts.validate_public_tree import INTERNAL_MARKERS, validate_public_tree

ROOT = Path(__file__).resolve().parents[2]


def test_repository_public_derivation_is_valid(tmp_path: Path):
    stage = tmp_path / "stage"
    subprocess.run(
        ["bash", str(ROOT / "mirror" / "derive-public-tree.sh"), str(ROOT), str(stage)],
        check=True,
    )
    assert validate_public_tree(stage) == []


def test_public_derivation_points_locks_at_public_registries(tmp_path: Path):
    stage = tmp_path / "stage"
    subprocess.run(
        ["bash", str(ROOT / "mirror" / "derive-public-tree.sh"), str(ROOT), str(stage)],
        check=True,
    )
    assert validate_public_tree(stage, for_publication=True) == []
    for relative in ("uv.lock", "app/frontend/bun.lock"):
        text = (stage / relative).read_text(encoding="utf-8")
        assert "pypi-proxy.dev.databricks.com" not in text
        assert "npm-proxy.cloud.databricks.com" not in text


def test_publication_policy_keeps_release_tooling_and_locks():
    policy = (ROOT / "mirror" / "publish-exclude.txt").read_text().splitlines()
    active = {line.strip().rstrip("/") for line in policy if line and not line.startswith("#")}
    assert ".github" not in active
    assert "scripts" not in active
    assert "uv.lock" not in active
    assert "app/frontend/bun.lock" not in active


def test_publication_policy_excludes_every_non_customer_bundle_target():
    policy = (ROOT / "mirror" / "publish-exclude.txt").read_text()
    private_targets = {
        path.name
        for path in (ROOT / "bundle" / "targets").glob("*.yml")
        if path.name not in {"fresh.yml", "upgrade.yml"}
    }
    for target in private_targets:
        assert f"bundle/targets/{target}" in policy


def test_validator_rejects_internal_marker(tmp_path: Path):
    stage = tmp_path / "stage"
    subprocess.run(
        ["bash", str(ROOT / "mirror" / "derive-public-tree.sh"), str(ROOT), str(stage)],
        check=True,
    )
    (stage / "leak.txt").write_text(f"owner={INTERNAL_MARKERS[1]}")
    assert any("internal marker" in error for error in validate_public_tree(stage))


def test_mirror_sync_uses_only_committed_origin_main():
    entrypoint = ROOT / "sync-mirror-v2.sh"
    if not entrypoint.is_file():
        pytest.skip("internal mirror entrypoint is not distributed")
    sync = entrypoint.read_text()
    assert 'git archive --format=tar "$ORIGIN_SHA"' in sync
    assert "origin/main" in sync
    assert 'release-check.sh" --full' in sync
    assert "--for-publication" in sync
    assert "bun run build" not in sync
    assert "/Users/" not in sync


def test_publication_requires_a_customer_accessible_dependency_lock(tmp_path: Path):
    lock = tmp_path / "uv.lock"
    lock.write_text('source = { registry = "https://pypi-proxy.dev.databricks.com/simple/" }\n')
    expected = "uv.lock: regenerate against public PyPI before publication"

    assert expected not in validate_public_tree(tmp_path)
    assert expected in validate_public_tree(tmp_path, for_publication=True)

    lock.write_text('source = { registry = "https://pypi.org/simple/" }\n')
    assert expected not in validate_public_tree(tmp_path, for_publication=True)
