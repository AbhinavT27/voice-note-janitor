#!/usr/bin/env bash
# Build download/voice-note-janitor.zip for the Claude app upload.
# The folder inside must be named exactly "voice-note-janitor" (= the skill name).
set -euo pipefail
cd "$(dirname "$0")/.."
rm -rf dist download/voice-note-janitor.zip && mkdir -p dist/stage/voice-note-janitor download
cp -r SKILL.md LICENSE README.md scripts samples references dist/stage/voice-note-janitor/
find dist/stage -name '__pycache__' -prune -exec rm -rf {} +
(cd dist/stage && zip -qr ../../download/voice-note-janitor.zip voice-note-janitor)
rm -rf dist
echo "built download/voice-note-janitor.zip"
