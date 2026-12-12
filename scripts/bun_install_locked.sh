#!/bin/bash
# Frozen Bun install for app/frontend that can go through an npm mirror.
#
# bun.lock is committed against the public npm registry (entries with an empty
# URL). Bun 1.3 always fetches those from registry.npmjs.org and ignores the
# configured registry, so networks that only allow a registry mirror cannot
# install. When COST_OBS_NPM_MIRROR is set (or ~/.npmrc names a non-npmjs
# registry), install from a scratch copy of the lock whose empty URLs point at
# the mirror. Bun still verifies every tarball against the committed sha512
# integrity, and the committed bun.lock is never modified.
set -Eeuo pipefail

FRONTEND="$(cd "${1:?usage: bun_install_locked.sh <frontend-dir>}" && pwd)"
MIRROR="${COST_OBS_NPM_MIRROR:-}"
if [[ -z "$MIRROR" && -f "$HOME/.npmrc" ]]; then
  MIRROR="$(sed -n 's/^registry[[:space:]]*=[[:space:]]*//p' "$HOME/.npmrc" | tail -1)"
fi
MIRROR="${MIRROR%/}"
if [[ -z "$MIRROR" || "$MIRROR" == "https://registry.npmjs.org" ]]; then
  cd "$FRONTEND"
  exec bun install --frozen-lockfile --ignore-scripts
fi

SCRATCH="$(mktemp -d "${TMPDIR:-/tmp}/cost-obs-bun.XXXXXX")"
trap 'rm -rf "$SCRATCH"' EXIT
cp "$FRONTEND/package.json" "$FRONTEND/bun.lock" "$SCRATCH/"
python3 - "$SCRATCH/bun.lock" "$MIRROR" <<'PY'
import re
import sys

path, mirror = sys.argv[1], sys.argv[2]
text = open(path, encoding="utf-8").read()
pattern = re.compile(r'\["((@[^/"]+/)?([^@"/]+))@([^"]+)", "", ')
text = pattern.sub(
    lambda m: f'["{m.group(1)}@{m.group(4)}", "{mirror}/{m.group(1)}/-/{m.group(3)}-{m.group(4)}.tgz", ',
    text,
)
open(path, "w", encoding="utf-8").write(text)
PY
echo "[INFO] Installing locked frontend packages through mirror $MIRROR"
(cd "$SCRATCH" && bun install --frozen-lockfile --ignore-scripts)
rm -rf "$FRONTEND/node_modules"
mv "$SCRATCH/node_modules" "$FRONTEND/node_modules"
