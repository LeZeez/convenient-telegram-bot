#!/usr/bin/env bash
# Setup: Python packages, .env, sandbox check.
# Safe to run again at any time: it only asks for what's still missing.
# Usage: ./setup.sh

set -euo pipefail          # stop on the first error, on unset variables, and on failures inside pipes
cd "$(dirname "$0")"       # run from the project folder, wherever you call the script from

# ---------------------------------------------------------------------------
# 1. Virtual environment + packages (uv if you have it: much faster; otherwise plain venv + pip)
#    Re-running installs anything requirements.txt gained since last time.
# ---------------------------------------------------------------------------
if command -v uv >/dev/null; then
    [ -d .venv ] || uv venv --python 3.13 .venv
    uv pip install -q --python .venv/bin/python -r requirements.txt
else
    # No uv: the venv uses whatever python3 is installed, so check its version first.
    # 3.11 is the oldest the packages accept (pydantic-ai, pillow); 3.13 is what the bot is tested on.
    version=$(python3 -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')
    if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))'; then
        echo "! Python $version is too old: 3.11 or newer is needed (3.13 recommended). Or install uv: it fetches 3.13 itself."
        exit 1
    elif ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 13))'; then
        echo "! Python $version should work, but the bot is tested on 3.13."
    fi
    [ -d .venv ] || python3 -m venv .venv
    .venv/bin/pip install -q -r requirements.txt
fi
echo "✓ Packages installed in .venv"

# ---------------------------------------------------------------------------
# 2. .env: create it, then ask only for the required keys that are still empty
# ---------------------------------------------------------------------------
[ -f .env ] || cp default/.env .env   # empty template, like the other defaults

env_has() {  # env_has KEY → success if KEY has a value in .env
    .venv/bin/python -c 'import sys; from dotenv import dotenv_values
sys.exit(0 if dotenv_values(".env").get(sys.argv[1]) else 1)' "$1"
}
env_set() {  # env_set KEY VALUE → write it with python-dotenv (handles quoting)
    # passed as environment variables, not arguments, so the value isn't visible in the process list
    KEY="$1" VALUE="$2" .venv/bin/python -c 'import os; from dotenv import set_key
set_key(".env", os.environ["KEY"], os.environ["VALUE"])'
}

if ! env_has BOT_TOKEN; then
    read -rp "BOT_TOKEN (from @BotFather): " value || true    # || true: don't crash if input runs out
    if [ -n "$value" ]; then env_set BOT_TOKEN "$value"; fi
fi

if ! env_has BOT_PASSWORD; then
    read -rsp "BOT_PASSWORD for /login (hidden, Enter = generate one): " value || true; echo   # -s: hide typing
    if [ -z "$value" ]; then
        # random, URL-safe (letters, digits, - and _): no spaces to break the /login command
        value=$(.venv/bin/python -c "import secrets; print(secrets.token_urlsafe(16))")
        echo "  Generated. Log in with: /login $value   (also saved in .env)"
    fi
    env_set BOT_PASSWORD "$value"
fi

if ! env_has API_KEY; then
    read -rsp "API_KEY (hidden): " value || true; echo
    if [ -n "$value" ]; then env_set API_KEY "$value"; fi
fi

missing=""
for key in BOT_TOKEN BOT_PASSWORD API_KEY; do
    env_has "$key" || missing="$missing $key"
done
if [ -n "$missing" ]; then
    echo "! Still empty in .env:$missing. Run ./setup.sh again or edit .env."
else
    echo "✓ .env has all required keys"
fi

# ---------------------------------------------------------------------------
# 3. Sandbox: the shell and file tools run inside bubblewrap. Being installed isn't enough:
#    Ubuntu 24.04+ blocks it by default (AppArmor), so actually start a tiny sandbox.
# ---------------------------------------------------------------------------
if ! command -v bwrap >/dev/null; then
    echo "! bubblewrap is not installed: sudo apt install bubblewrap (or your distro's equivalent)"
elif bwrap --ro-bind / / --dev /dev --proc /proc true 2>/dev/null; then
    echo "✓ Sandbox works"
else
    echo "! bubblewrap is installed but can't start a sandbox. On Ubuntu 24.04+, allow it with:"
    echo "    printf 'abi <abi/4.0>,\ninclude <tunables/global>\nprofile bwrap /usr/bin/bwrap flags=(unconfined) {\n  userns,\n}\n' | sudo tee /etc/apparmor.d/bwrap"
    echo "    sudo apparmor_parser -r /etc/apparmor.d/bwrap"
    echo "  Until then, the shell and file tools will fail (or turn them off in config.yaml)."
fi

echo
echo "Done! Start the bot with: ./run.sh"
