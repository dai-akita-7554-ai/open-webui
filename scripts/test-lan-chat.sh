#!/usr/bin/env bash
# Run the local suite without inheriting production database or API settings.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
root=$PWD
python_bin=${LAN_CHAT_PYTHON:-"$root/../env/bin/python"}
if [[ ! -x "$python_bin" ]]; then
    echo 'Set LAN_CHAT_PYTHON to the Python executable in the development environment.' >&2
    exit 1
fi
if ! command -v node >/dev/null; then
    for bin in "$root"/../node-v22*/bin; do
        if [[ -x "$bin/node" ]]; then export PATH="$bin:$PATH"; break; fi
    done
fi
node scripts/encryption/artifact.mjs
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
mkdir "$scratch"/{data,static,home}
APP_BUILD_HASH=${APP_BUILD_HASH:-$(git rev-parse HEAD)}
export APP_BUILD_HASH
repo=${LAN_CHAT_REPO:-$root}
base=${LAN_CHAT_BASE:-}
if [[ -z "$base" ]]; then
    base=$(git -C "$repo" describe --tags --match 'lan-chat-v*' --abbrev=0 "$APP_BUILD_HASH^" 2>/dev/null || true)
fi
if [[ -n "$base" ]]; then
    if [[ "$repo" == "$root" ]]; then
        changes=$(git diff --name-only "$base")
        untracked=$(git ls-files --others --exclude-standard)
        changes+=$'\n'"$untracked"
    else
        changes=$(git -C "$repo" diff --name-only "$base" "$APP_BUILD_HASH")
    fi
    if grep -Eq '^src/(lib/(components|i18n)|routes)/' <<< "$changes" &&
       ! grep -Eq '^backend/open_webui/utils/guide_manual.py$' <<< "$changes" &&
       ! grep -Eq '^backend/tests/.*guide' <<< "$changes"; then
        echo 'WARNING: UI changed without guide or guide test changes. Review help coverage.' >&2
    fi
fi
for test in test_guide_regression test_guide_coverage test_vault_guide test_vault_queries; do
    test -s "backend/tests/$test.py"
done
(
    cd backend
    env -i PATH="$PATH" HOME="$scratch/home" LANG=C.UTF-8 \
        DATA_DIR="$scratch/data" STATIC_DIR="$scratch/static" \
        DATABASE_URL="sqlite:///$scratch/data/webui.db" WEBUI_SECRET_KEY="$(openssl rand -hex 32)" \
        OFFLINE_MODE=true RAG_EMBEDDING_ENGINE=ollama DO_NOT_TRACK=true \
        ENABLE_VERSION_UPDATE_CHECK=false ANONYMIZED_TELEMETRY=false \
        "$python_bin" -B -m unittest discover -s tests -p 'test_*.py' -v
)
"$python_bin" -B scripts/test_lan_chat_icons.py
node node_modules/@sveltejs/kit/svelte-kit.js sync
node node_modules/vitest/vitest.mjs run
echo "LAN Chat local tests passed ($APP_BUILD_HASH)"
