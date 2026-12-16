#!/usr/bin/env bash
# Check a clean, immutable source snapshot before invoking the local installer.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
repo=$PWD
mode=${1:---check}
if [[ $# -gt 1 || ( "$mode" != --check && "$mode" != --deploy ) ]]; then
    echo "Usage: $0 [--check | --deploy]" >&2
    exit 2
fi
check_source() {
    if [[ -n $(git status --porcelain) || $(git rev-parse HEAD) != "$APP_BUILD_HASH" ]]; then
        echo 'Commit the changes and start again. The source changed or has uncommitted files.' >&2
        exit 1
    fi
}
export APP_BUILD_HASH=$(git rev-parse HEAD)
check_source
installer=${LAN_CHAT_INSTALLER:-"$HOME/lan-chat/install-tested-release"}
if [[ "$mode" == --deploy ]]; then
    [[ -x "$installer" ]] || { echo 'Missing local LAN Chat installer.' >&2; exit 1; }
    [[ $(git branch --show-current) == lan-chat ]] || { echo 'Deploy from lan-chat only.' >&2; exit 1; }
    git tag --points-at "$APP_BUILD_HASH" --format='%(objecttype) %(refname:short)' |
        grep -E '^tag lan-chat-v[0-9]+\.[0-9]+\.[0-9]+$' ||
        { echo 'The release must have an annotated LAN Chat version tag.' >&2; exit 1; }
fi

export LAN_CHAT_PYTHON=${LAN_CHAT_PYTHON:-"$repo/../env/bin/python"}
browser_python=${LAN_CHAT_BROWSER_PYTHON:-"$repo/../multimodal/qa/bin/python"}
if ! command -v node >/dev/null; then
    for bin in "$repo"/../node-v22*/bin; do
        if [[ -x "$bin/node" ]]; then export PATH="$bin:$PATH"; break; fi
    done
fi

if [[ -n ${LAN_CHAT_BRANDING_DIR:-} ]]; then
    LAN_CHAT_BRANDING_DIR=$(realpath -e -- "$LAN_CHAT_BRANDING_DIR")
fi
stage=$(mktemp -d "$repo/../lan-stage.XXXXXXXX")
trap 'rm -rf -- "$stage"' EXIT
git archive "$APP_BUILD_HASH" | tar -xf - -C "$stage"
cp -a node_modules "$stage/node_modules"
# The offline Python runtime is provisioned locally, not downloaded by npm.
cp -a static/pyodide/. "$stage/static/pyodide/"
(
    cd "$stage"
    export LAN_CHAT_REPO="$repo"
    bash scripts/test-lan-chat.sh
    # Personalize only the disposable source snapshot, before Vite copies its assets.
    branding=${LAN_CHAT_BRANDING_DIR:-"$HOME/lan-chat/branding"}
    if [[ -n ${LAN_CHAT_BRANDING_DIR:-} || -e "$branding" ]]; then
        "$LAN_CHAT_PYTHON" -B scripts/lan_chat_icons.py "$branding"
    else
        "$LAN_CHAT_PYTHON" -B scripts/lan_chat_icons.py
    fi
    export npm_package_version=$(node -p 'require("./package.json").version')
    node --max-old-space-size=12288 node_modules/vite/bin/vite.js build
    "$browser_python" -B scripts/check-lan-guide.py "$stage"
)
check_source
echo "Verified LAN Chat release $APP_BUILD_HASH"
if [[ "$mode" == --deploy ]]; then
    "$installer" "$stage" "$APP_BUILD_HASH"
fi
