#!/usr/bin/env bash
# Exercise the public entry point. No sudo, packages, users or services.
set -euo pipefail
cd -- "$(dirname -- "$0")/.."
bash -n install.sh
bash -n deploy/install-ubuntu.sh
bash install.sh --help | grep -F -- '--dry-run'
if bash install.sh --unknown 2>/dev/null; then
    echo 'Unexpected argument accepted' >&2
    exit 1
fi
if bash install.sh --verify --install 2>/dev/null; then
    echo 'Conflicting modes accepted' >&2
    exit 1
fi
if (( EUID != 0 )); then
    if result=$(bash -s -- --dry-run <install.sh 2>&1); then
        echo 'Dry run did not require root' >&2
        exit 1
    fi
    grep -F 'Run with sudo' <<<"$result"
fi
# No network unless requested. The release pin must not change silently.
release=$(sed -n 's/^readonly revision=//p' install.sh)
[[ $release =~ ^[0-9a-f]{40}$ ]]
if [[ ${1:-} == --online ]]; then
    result=$(bash -s -- --verify <install.sh)
    grep -Fx "Release verified: $release" <<<"$result"
fi
