from __future__ import annotations

import json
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
    assert validate_public_tree(stage, for_publication=True) == []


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


def test_public_derivation_ships_setup_notebooks_but_not_root_notebooks(tmp_path: Path):
    stage = tmp_path / "stage"
    subprocess.run(
        ["bash", str(ROOT / "mirror" / "derive-public-tree.sh"), str(ROOT), str(stage)],
        check=True,
    )
    shipped = sorted(path.name for path in (stage / "setup" / "notebooks").glob("*.py"))
    assert shipped == sorted(path.name for path in (ROOT / "setup" / "notebooks").glob("*.py"))
    assert not (stage / "notebooks").exists()


def test_validator_rejects_missing_job_notebook(tmp_path: Path):
    stage = tmp_path / "stage"
    subprocess.run(
        ["bash", str(ROOT / "mirror" / "derive-public-tree.sh"), str(ROOT), str(stage)],
        check=True,
    )
    (stage / "setup" / "notebooks" / "03_seed_genie.py").unlink()
    assert any(
        "setup/notebooks/03_seed_genie is missing" in error for error in validate_public_tree(stage)
    )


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


@pytest.mark.parametrize(
    ("path", "original", "replacement", "expected"),
    [
        (
            "uv.lock",
            "https://pypi.org/simple",
            "https://example.invalid/simple",
            "non-public registry",
        ),
        (
            "uv.lock",
            "https://files.pythonhosted.org/packages/",
            "https://example.invalid/packages/",
            "non-public or unhashed artifact",
        ),
        (
            "app/frontend/bun.lock",
            '"jspdf@{jspdf}", ""',
            '"jspdf@{jspdf}", "https://example.invalid/jspdf/-/jspdf-{jspdf}.tgz"',
            "non-public registry",
        ),
        (
            "app/frontend/bun.lock",
            '"fflate": "^0.8.1"',
            '"fflate": "https://example.invalid/fflate.tgz"',
            "non-registry dependency",
        ),
        (
            "app/frontend/bun.lock",
            '"@typescript/native": "npm:typescript@',
            '"@typescript/native": "npm:https://example.invalid/typescript@',
            "non-registry dependency",
        ),
        (
            "app/frontend/bunfig.toml",
            "https://registry.npmjs.org/",
            "https://example.invalid/",
            "expected the public npm registry",
        ),
        (
            "app/requirements.txt",
            "fastapi==",
            "--index-url https://example.invalid/ #",
            "only pinned",
        ),
    ],
)
def test_publication_rejects_nonportable_dependency_sources(
    tmp_path: Path, path: str, original: str, replacement: str, expected: str
):
    stage = tmp_path / "stage"
    subprocess.run(
        ["bash", str(ROOT / "mirror" / "derive-public-tree.sh"), str(ROOT), str(stage)],
        check=True,
    )
    target = stage / path
    version = json.loads((stage / "app/frontend/package.json").read_text())["dependencies"]["jspdf"]
    original = original.replace("{jspdf}", version)
    replacement = replacement.replace("{jspdf}", version)
    content = target.read_text()
    assert original in content
    target.write_text(content.replace(original, replacement, 1))

    assert not any(expected in error for error in validate_public_tree(stage))
    assert any(expected in error for error in validate_public_tree(stage, for_publication=True))
