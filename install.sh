#!/usr/bin/env bash
# Cloud Core Panel • https://github.com/swaponmahmud/CloudCorePanel
# Run from an interactive SSH session on Ubuntu Server.
# Keep all actions in main so Bash must receive the complete function first.
set +x
set -Eeuo pipefail
umask 077
export PATH=/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C
unset CDPATH ENV BASH_ENV

readonly repo=https://github.com/swaponmahmud/CloudCorePanel.git
readonly revision=1aa4efb26ff83e1c55509f2147462b12c8a9f0dc
readonly installer_sha256=0c8945b4b22fe9a972feab9788612fe5a9a1708fecd0b6702a7763ad0e0b2f1e
stage=''

fail() {
    printf 'Cloud Core Panel: %s\n' "$*" >&2
    exit 1
}

cleanup() {
    case "$stage" in
        /root/ccp-setup.????????????|/tmp/ccp-setup.????????????)
            rm -rf -- "$stage" ;;
    esac
}

check_host() {
    (( EUID == 0 )) || fail 'Run with sudo in an interactive SSH session.'
    [[ -f /etc/os-release && -d /run/systemd/system ]] ||
        fail 'Ubuntu Server with systemd is required.'
    # shellcheck disable=SC1091
    . /etc/os-release
    case "$ID:$VERSION_ID" in
        ubuntu:22.04|ubuntu:24.04) ;;
        *) fail 'Only Ubuntu Server 22.04 and 24.04 are supported.' ;;
    esac
    [[ -d /root && ! -L /root && $(stat -c %u /root) == 0 &&
        $(stat -c %a /root) =~ [0145][0145]$ ]] || fail 'Check ownership and permissions on /root.'

    # Existing public listeners belong to their applications. The pinned
    # installer selects compatible server packages and checks their owners.
    local path
    for path in /opt/cloud-core-panel /etc/cloud-core-panel /var/lib/cloud-core-panel \
        /usr/sbin/policy-rc.d /www/server/panel /usr/local/{cpanel,psa,CyberCP,hestia,directadmin,ispconfig}; do
        [[ ! -e $path && ! -L $path ]] || fail "Existing panel or startup policy at $path. Inspect before continuing."
    done
    if command -v ss >/dev/null; then
        local listeners
        listeners=$(ss -H -ltn)
        if grep -Eq ':(2087|2088)[[:space:]]' <<<"$listeners"; then
            fail 'Private panel ports 2087 and 2088 must be free. No service was stopped.'
        fi
    fi
}

prepare_tools() {
    local mode=$1 tool
    local -a missing=()
    for tool in git python3 openssl ss debconf-set-selections runuser flock sudo; do
        command -v "$tool" >/dev/null || missing+=("$tool")
    done
    [[ -s /etc/ssl/certs/ca-certificates.crt ]] || missing+=(ca-certificates)
    (( ${#missing[@]} )) || return 0
    [[ $mode == --install ]] || fail "Missing prerequisites: ${missing[*]}. Dry run will not install packages."
    printf 'Preparing prerequisites: %s\n' "${missing[*]}"
    (
        umask 022
        export DEBIAN_FRONTEND=noninteractive
        apt-get -o APT::Update::Error-Mode=any update
        apt-get -y -o Dpkg::Options::=--force-confold --no-install-recommends --no-remove install \
            ca-certificates git python3 openssl iproute2 debconf util-linux sudo
    )
}

fetch_release() {
    # No GitHub credentials, user-defined URL rewrites or checkout hooks.
    export GIT_TERMINAL_PROMPT=0 GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null
    unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_CONFIG_COUNT GIT_CONFIG_PARAMETERS \
        GIT_TEMPLATE_DIR GIT_OBJECT_DIRECTORY GIT_ALTERNATE_OBJECT_DIRECTORIES GIT_SSL_NO_VERIFY
    git init -q --template= "$stage"
    git -C "$stage" -c credential.helper= fetch --quiet --no-tags --depth=1 "$repo" "$revision"
    git -C "$stage" checkout --quiet --detach "$revision"
    [[ $(git -C "$stage" rev-parse HEAD) == "$revision" ]] || fail 'Release revision mismatch.'
    (
        cd "$stage"
        printf '%s  %s\n' "$installer_sha256" deploy/install-ubuntu.sh | sha256sum --check -
        bash -n deploy/install-ubuntu.sh
        bash -n deploy/renew-nginx
    )
}

main() {
    local mode=${1:---install} base=/root
    local -a features=(--app-users --store --apps)
    (( $# <= 1 )) || fail 'Use only one mode. See --help.'
    case "$mode" in
        -h|--help)
            printf '%s\n' 'Cloud Core Panel v0.6.0 | Ubuntu Server 22.04 / 24.04' \
                '  --verify   Download and verify the pinned public release without installing.' \
                '  --dry-run  Verify the release and check this host without installing packages.' \
                '  --install  Reuse compatible services and install missing packages (default).'
            return 0 ;;
        --verify)
            command -v git >/dev/null || fail 'Install git to use --verify.'
            if (( EUID != 0 )); then base=/tmp; fi ;;
        --install|--dry-run)
            check_host
            if [[ $mode == --install ]]; then
                # stdin may be the curl pipe. Only the installer gets the terminal.
                ( [[ -t 0 ]] ) 2>/dev/null </dev/tty ||
                    fail 'Open an interactive SSH terminal first. No password is read from the pipe.'
            fi
            prepare_tools "$mode" ;;
        *) fail 'Unknown mode. See --help.' ;;
    esac
    stage=$(mktemp -d "$base/ccp-setup.XXXXXXXXXXXX")
    trap cleanup EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM
    trap 'exit 129' HUP
    printf 'Cloud Core Panel v0.6.0 | downloading %s\n' "$revision"
    fetch_release
    printf 'Release verified: %s\n' "$revision"
    if [[ $mode == --verify ]]; then return 0; fi

    bash "$stage/deploy/install-ubuntu.sh" --dry-run "${features[@]}"
    if [[ $mode == --dry-run ]]; then return 0; fi
    printf '%s\n' 'Existing packages may be updated. Back up sites and databases before proceeding.' \
        'To cancel before setup, press Ctrl+C at the administrator prompt.'
    bash "$stage/deploy/install-ubuntu.sh" --install "${features[@]}" </dev/tty
}

# Keep this call last. Never use the download stream for prompts.
{
    main "$@"
} </dev/null
