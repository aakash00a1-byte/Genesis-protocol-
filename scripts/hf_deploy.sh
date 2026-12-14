#!/usr/bin/env bash
# Deploy the current repository state to the Hugging Face Space git repo.
#
# Why this exists: the HF Space (GenesisNo/Genesis-Automaton) is a STANDALONE
# git repo, not linked to GitHub. A `git push` to GitHub does NOT update the
# Space. This script mirrors the repo into the Space repo and pushes, so the
# Space rebuilds with the current code.
#
# Usage:
#   HF_TOKEN=hf_xxxxxxxx bash scripts/hf_deploy.sh
#
# Env overrides:
#   HF_SPACE_REPO   Space id (default: GenesisNo/Genesis-Automaton)
#   HF_USERNAME     Basic-auth username (default: hf); the token is the password
#   SRC_DIR         Source repo root (default: this script's parent dir)
set -euo pipefail

: "${HF_TOKEN:?Set HF_TOKEN to a Hugging Face WRITE token (https://huggingface.co/settings/tokens)}"
SPACE="${HF_SPACE_REPO:-GenesisNo/Genesis-Automaton}"
HF_USERNAME="${HF_USERNAME:-hf}"
SRC="${SRC_DIR:-$(cd "$(dirname "$0")/.." && pwd)}"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

# `android` is excluded because the Space is the Python web app, and HF's
# pre-receive hook rejects binary files: the bundled .ttf fonts made every
# deploy fail with "Your push was rejected because it contains binary files".
# Never mirror a tree that carries binaries into the Space.
EXCLUDES=(
  '.git' '.env' '.venv' 'venv' '__pycache__' '*.pyc' '*.db'
  'node_modules' '.agents' '.openhands' '.pytest_cache' '.ruff_cache'
  '.agent_tmp' '.mypy_cache' 'workspace' 'android'
  # Review evidence, not runtime: 2 MB of PNGs would hit the same binary
  # pre-receive rejection as the Android fonts.
  'docs/screenshots'
)

echo "[1/5] Cloning Space ${SPACE} ..."
git clone --quiet "https://${HF_USERNAME}:${HF_TOKEN}@huggingface.co/spaces/${SPACE}" "$WORK/space"

echo "[2/5] Preserving Space metadata (README front-matter, .gitattributes) ..."
cp "$WORK/space/README.md" "$WORK/README.space.md"
if [ -f "$WORK/space/.gitattributes" ]; then
  cp "$WORK/space/.gitattributes" "$WORK/gitattributes.space"
fi

echo "[3/5] Mirroring repository into Space ..."
tar_args=()
for e in "${EXCLUDES[@]}"; do tar_args+=(--exclude="$e"); done
( cd "$SRC" && tar "${tar_args[@]}" -cf - . ) | ( cd "$WORK/space" && tar -xf - )

# The skills page catalogs the repository's instruction packs. Ship the
# manifests only: `.agents` also holds a PDF and helper scripts, and HF's
# pre-receive hook rejects binaries (see EXCLUDES above).
# Dockerfile.hf copies .agents/, so the directory must exist even when the
# source tree has no manifests: git does not track empty directories.
mkdir -p "$WORK/space/.agents/skills"
touch "$WORK/space/.agents/skills/.keep"
if [ -d "$SRC/.agents/skills" ]; then
  while IFS= read -r -d '' manifest; do
    rel="${manifest#"$SRC/"}"
    mkdir -p "$WORK/space/$(dirname "$rel")"
    cp "$manifest" "$WORK/space/$rel"
  done < <(find "$SRC/.agents/skills" -mindepth 2 -maxdepth 2 -name SKILL.md -print0)
fi

# Record the source commit inside the Space, so /api/debug reports the code
# that is actually running instead of a hardcoded literal.
SHA="$(cd "$SRC" && git rev-parse HEAD 2>/dev/null || echo unknown)"
mkdir -p "$WORK/space/deploy"
printf '%s\n' "$SHA" > "$WORK/space/deploy/sha.txt"

echo "[4/5] Restoring Space README/.gitattributes and HF Dockerfile ..."
cp "$WORK/README.space.md" "$WORK/space/README.md"
[ -f "$WORK/gitattributes.space" ] && cp "$WORK/gitattributes.space" "$WORK/space/.gitattributes"
cp "$WORK/space/Dockerfile.hf" "$WORK/space/Dockerfile"

echo "[5/5] Committing and pushing ..."
cd "$WORK/space"
git add -A
if git diff --cached --quiet; then
  echo "Nothing to deploy (Space already matches this repo)."
  exit 0
fi
SHORT="${SHA:0:7}"
git -c user.name="genesis-deploy" -c user.email="deploy@genesis.local" \
  commit -q -m "deploy: sync from GitHub main (${SHORT})"
git push --quiet origin HEAD:main
echo "Deployed ${SHORT} (${SHA}). The HF Space will rebuild automatically."
