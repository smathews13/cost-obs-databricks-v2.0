#!/bin/bash
set -Eeuo pipefail

if [[ $# -ne 2 ]]; then
  echo "Usage: bash mirror/derive-public-tree.sh <source-tree> <empty-stage-tree>" >&2
  exit 2
fi

SOURCE="$(cd "$1" && pwd)"
STAGE="$2"
EXCLUDES="$SOURCE/mirror/publish-exclude.txt"

[[ -f "$EXCLUDES" ]] || {
  echo "[ERROR] Missing publication policy: $EXCLUDES" >&2
  exit 1
}
[[ "$SOURCE" != "$(cd "$(dirname "$STAGE")" && pwd)/$(basename "$STAGE")" ]] || {
  echo "[ERROR] Source and stage must be different directories." >&2
  exit 1
}

mkdir -p "$STAGE"
[[ -z "$(ls -A "$STAGE")" ]] || {
  echo "[ERROR] Public stage must be empty: $STAGE" >&2
  exit 1
}

rsync -a --delete --exclude-from="$EXCLUDES" "$SOURCE/" "$STAGE/"

# Defense in depth: these customer/internal surfaces must never survive a
# malformed rsync pattern or a future change in directory layout.
rm -rf \
  "$STAGE/app/frontend/public/brand/domain-icons" \
  "$STAGE/app/static/brand/domain-icons" \
  "$STAGE/notebooks" \
  "$STAGE/thumbnails"
rm -f \
  "$STAGE/app/backend/routers/budget.py" \
  "$STAGE/app/frontend/src/components/BudgetView.tsx" \
  "$STAGE/app/frontend/src/components/ForecastingView.tsx"

# Internal locks resolve through Databricks registry proxies, which mirror the
# public registries path for path (same files, same hashes). Point the public
# copies at the public registries so customers can install from them.
python3 - "$STAGE" <<'PY'
import sys
from pathlib import Path

stage = Path(sys.argv[1])
rewrites = {
    "uv.lock": (
        ('"https://pypi-proxy.dev.databricks.com/simple/"', '"https://pypi.org/simple"'),
        ("https://pypi-proxy.dev.databricks.com/packages/", "https://files.pythonhosted.org/packages/"),
    ),
    "app/frontend/bun.lock": (
        ("https://npm-proxy.cloud.databricks.com/", "https://registry.npmjs.org/"),
    ),
}
for relative, pairs in rewrites.items():
    path = stage / relative
    if not path.is_file():
        continue
    text = path.read_text(encoding="utf-8")
    for old, new in pairs:
        text = text.replace(old, new)
    path.write_text(text, encoding="utf-8")
PY
