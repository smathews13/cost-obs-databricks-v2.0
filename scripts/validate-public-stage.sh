#!/bin/bash
set -Eeuo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
STAGE="${1:-}"

[[ -n "$STAGE" && -d "$STAGE" && ( $# -eq 1 || ( $# -eq 2 && "$2" == "--for-publication" ) ) ]] || {
  echo "Usage: bash scripts/validate-public-stage.sh <derived-public-tree> [--for-publication]" >&2
  exit 2
}
command -v gitleaks >/dev/null 2>&1 || {
  echo "[ERROR] gitleaks is required for public-stage validation." >&2
  exit 1
}

python3 "$ROOT/scripts/validate_public_tree.py" "$@"
gitleaks detect \
  --source "$STAGE" \
  --no-git \
  --redact \
  --config "$ROOT/.gitleaks.toml"
echo "[OK] Exact public stage passed policy and gitleaks validation."
