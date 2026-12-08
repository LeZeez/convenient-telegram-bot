#!/usr/bin/env bash
# Start the bot. Usage: ./run.sh   (stop it with Ctrl+C)

set -euo pipefail
cd "$(dirname "$0")"   # run from the project folder, wherever you call the script from

if [ ! -x .venv/bin/python ] || [ ! -f .env ]; then
    echo "Not set up yet: run ./setup.sh first."
    exit 1
fi

exec .venv/bin/python app.py   # exec: the bot replaces this script, so Ctrl+C goes straight to it
