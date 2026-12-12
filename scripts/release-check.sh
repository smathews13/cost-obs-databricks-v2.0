#!/bin/bash
set -Eeuo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
FRONTEND="$ROOT/app/frontend"
MODE="full"
SKIP_PUBLIC_TREE=false
WORK_DIR=""

fail() {
  echo "[ERROR] $*" >&2
  exit 1
}

cleanup() {
  local exit_code=$?
  trap - EXIT INT TERM HUP
  [[ -z "$WORK_DIR" || ! -d "$WORK_DIR" ]] || rm -rf "$WORK_DIR"
  exit "$exit_code"
}
trap cleanup EXIT INT TERM HUP

while [[ $# -gt 0 ]]; do
  case "$1" in
    --fast) MODE="fast" ;;
    --full) MODE="full" ;;
    --skip-public-tree) SKIP_PUBLIC_TREE=true ;;
    *)
      echo "Usage: bash scripts/release-check.sh [--fast|--full] [--skip-public-tree]" >&2
      exit 2
      ;;
  esac
  shift
done
[[ "$MODE" == "fast" || "$SKIP_PUBLIC_TREE" == "false" ]] \
  || fail "--skip-public-tree is only valid for the mirror's fast preflight."

for command_name in bun git rsync uv; do
  command -v "$command_name" >/dev/null 2>&1 || fail "$command_name is required."
done
PYTHON_VERSION="$(<"$ROOT/.python-version")"
PYTHON="$(uv --no-config python find --system "$PYTHON_VERSION")" \
  || fail "Python $PYTHON_VERSION is required; install it before running the gate."
# The validators and the public-stage subprocesses must see the same runtime.
export PATH="$(dirname "$PYTHON"):$PATH"
[[ "$SKIP_PUBLIC_TREE" == "true" ]] || command -v gitleaks >/dev/null 2>&1 \
  || fail "gitleaks is required."

run_bounded() {
  python3 "$ROOT/scripts/run_with_timeout.py" "$@"
}

run_hermetic_pytest() {
  local seconds="$1"
  shift
  run_bounded "$seconds" env \
    -u DATABRICKS_HOST -u DATABRICKS_TOKEN -u DATABRICKS_CONFIG_PROFILE \
    -u DATABRICKS_CLIENT_ID -u DATABRICKS_CLIENT_SECRET -u DATABRICKS_AUTH_TYPE \
    DATABRICKS_CONFIG_FILE=/dev/null PYTHONPATH="$ROOT:$ROOT/app" \
    uv --no-config run --frozen pytest -q "$@"
}

file_digest() {
  python3 - "$1" <<'PY'
import hashlib
import sys
from pathlib import Path
print(hashlib.sha256(Path(sys.argv[1]).read_bytes()).hexdigest())
PY
}

compare_trees() {
  python3 - "$1" "$2" <<'PY'
import sys
from pathlib import Path

def files(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file()
    }

expected = files(Path(sys.argv[1]))
actual = files(Path(sys.argv[2]))
errors = []
for relative in sorted(expected.keys() | actual.keys()):
    if relative not in expected:
        errors.append(f"unexpected generated file: {relative}")
    elif relative not in actual:
        errors.append(f"missing generated file: {relative}")
    elif expected[relative] != actual[relative]:
        errors.append(f"content mismatch: {relative}")
for error in errors:
    print(f"[ERROR] static comparison: {error}", file=sys.stderr)
raise SystemExit(bool(errors))
PY
}

compare_requirements() {
  python3 - "$1" "$2" <<'PY'
import difflib
import sys
from pathlib import Path

def body(path: str) -> list[str]:
    lines = Path(path).read_text().splitlines(keepends=True)
    while lines and lines[0].startswith("#"):
        lines.pop(0)
    return lines

committed = body(sys.argv[1])
generated = body(sys.argv[2])
if committed != generated:
    sys.stdout.writelines(
        difflib.unified_diff(
            committed,
            generated,
            fromfile="app/requirements.txt",
            tofile="uv export",
        )
    )
    raise SystemExit(1)
PY
}

cd "$ROOT"
git rev-parse --is-inside-work-tree >/dev/null 2>&1 \
  || fail "Release checks must run in a Git worktree."
EXPECTED_BUN="$(python3 - "$FRONTEND/package.json" <<'PY'
import json
import sys
from pathlib import Path
value = json.loads(Path(sys.argv[1]).read_text()).get("packageManager", "")
if not value.startswith("bun@"):
    raise SystemExit("package.json must pin packageManager to bun@<version>")
print(value.removeprefix("bun@"))
PY
)"
[[ "$(bun --version)" == "$EXPECTED_BUN" ]] \
  || fail "Bun $EXPECTED_BUN is required; found $(bun --version)."

WORK_DIR="$(mktemp -d "${TMPDIR:-/tmp}/cost-obs-v2-release.XXXXXX")"
BUILD_OUT="$WORK_DIR/static"
PUBLIC_STAGE="$WORK_DIR/public"
EXPORTED_REQUIREMENTS="$WORK_DIR/requirements.txt"

[[ -z "$(git status --porcelain --untracked-files=all -- app/static)" ]] \
  || fail "app/static has uncommitted changes."

if [[ "$MODE" == "full" ]]; then
  echo "[INFO] Self-testing bounded command cleanup..."
  python3 "$ROOT/scripts/run_with_timeout.py" --self-test
fi

echo "[INFO] Validating package sources before install..."
python3 "$ROOT/scripts/validate_public_tree.py" "$ROOT" --dependencies-only

echo "[INFO] Installing locked Python and frontend dependencies..."
run_bounded 300 uv --no-config sync --frozen --extra dev
PACKAGE_BEFORE="$(file_digest "$FRONTEND/package.json")"
LOCK_BEFORE="$(file_digest "$FRONTEND/bun.lock")"
run_bounded 300 bash "$ROOT/scripts/bun_install_locked.sh" "$FRONTEND"
[[ "$(file_digest "$FRONTEND/package.json")" == "$PACKAGE_BEFORE" ]] \
  || fail "Frozen Bun install changed package.json."
[[ "$(file_digest "$FRONTEND/bun.lock")" == "$LOCK_BEFORE" ]] \
  || fail "Frozen Bun install changed bun.lock."

echo "[INFO] Running deterministic frontend checks..."
(
  cd "$FRONTEND"
  run_bounded 180 bun run lint
  run_bounded 180 bun run typecheck
  run_bounded 180 bun run test
  run_bounded 180 bun run vite build --outDir "$BUILD_OUT" --emptyOutDir
)
compare_trees "$ROOT/app/static" "$BUILD_OUT" \
  || fail "Production build differs from committed app/static."

echo "[INFO] Checking generated customer artifacts..."
run_bounded 60 uv --no-config run --frozen python scripts/check_docs.py
run_bounded 60 uv --no-config run --frozen python scripts/generate_mv_share_runbook.py --check
run_bounded 60 uv --no-config run --frozen python scripts/generate_thumbnail.py --check
if [[ "$MODE" == "full" ]]; then
  run_bounded 120 uv --no-config run --frozen python scripts/generate_architecture_pdf.py --check
fi

if [[ "$MODE" == "full" ]]; then
  # P0-06: validate both customer targets from the committed tree. Needs a
  # Databricks CLI profile for any workspace; values are placeholders.
  BUNDLE_PROFILE="${COST_OBS_BUNDLE_PROFILE:-${DATABRICKS_CONFIG_PROFILE:-}}"
  [[ -n "$BUNDLE_PROFILE" ]] \
    || fail "Set COST_OBS_BUNDLE_PROFILE to a Databricks CLI profile so the fresh and upgrade bundle targets can be validated."
  for target in fresh upgrade; do
    echo "[INFO] Validating bundle target $target..."
    (
      cd "$ROOT/bundle"
      run_bounded 180 databricks bundle validate -t "$target" --profile "$BUNDLE_PROFILE" \
        --var="catalog=release_check_catalog" \
        --var="schema=cost_obs" \
        --var="warehouse_id=0000000000000000"
    ) || fail "Bundle target $target failed validation."
  done
  # P0-01: run the temporal list-price join on fixture rows in a real warehouse.
  [[ -n "${COST_OBS_RELEASE_WAREHOUSE_ID:-}" ]] \
    || fail "Set COST_OBS_RELEASE_WAREHOUSE_ID to a SQL warehouse for the temporal pricing check."
  echo "[INFO] Running temporal pricing fixtures on warehouse $COST_OBS_RELEASE_WAREHOUSE_ID..."
  PYTHONPATH="$ROOT:$ROOT/app" run_bounded 300 uv --no-config run --frozen python \
    "$ROOT/scripts/verify_temporal_pricing.py" \
    --profile "$BUNDLE_PROFILE" --warehouse-id "$COST_OBS_RELEASE_WAREHOUSE_ID" \
    || fail "Temporal pricing fixtures failed."
fi

echo "[INFO] Running static Python and bundle checks..."
run_bounded 180 uv --no-config run --frozen ruff check app/backend setup/python \
  scripts/check_docs.py scripts/generate_thumbnail.py \
  scripts/generate_architecture_pdf.py scripts/generate_mv_share_runbook.py \
  scripts/run_with_timeout.py \
  scripts/validate_public_tree.py scripts/tests
run_hermetic_pytest 180 \
  app/backend/tests/test_bundle_targets.py scripts/tests

if [[ "$MODE" == "full" ]]; then
  echo "[INFO] Checking locks, exported runtime dependencies, and canonical backend tests..."
  uv --no-config lock --check --offline
  uv --no-config export --locked --offline --no-dev --no-hashes --no-emit-project \
    --format requirements-txt --output-file "$EXPORTED_REQUIREMENTS"
  compare_requirements "$ROOT/app/requirements.txt" "$EXPORTED_REQUIREMENTS" \
    || fail "app/requirements.txt differs from the locked runtime export."
  run_hermetic_pytest 300 \
    --cov=app/backend --cov=setup/python \
    --cov-report=term-missing \
    --cov-report=xml:"$ROOT/coverage.xml" \
    app/backend/tests
else
  run_hermetic_pytest 180 \
    app/backend/tests/test_bundle_targets.py \
    app/backend/tests/test_mv_share_runbook.py
fi

echo "[INFO] Checking all tracked shell scripts..."
while IFS= read -r -d '' script; do
  [[ -f "$ROOT/$script" ]] || continue
  bash -n "$ROOT/$script"
done < <(git ls-files -z '*.sh')

if [[ "$SKIP_PUBLIC_TREE" == "false" ]]; then
  echo "[INFO] Deriving and validating the exact public stage..."
  bash "$ROOT/mirror/derive-public-tree.sh" "$ROOT" "$PUBLIC_STAGE"
  bash "$ROOT/scripts/validate-public-stage.sh" "$PUBLIC_STAGE"
fi

echo "[OK] $MODE release gate passed."
