#!/usr/bin/env bash
set -eu
cd "$(dirname "$0")"
umask 077
python3 -c 'import tkinter' || { echo 'Cần Python 3 có Tk. Trên Ubuntu: sudo apt install python3-tk python3-venv'; exit 1; }
env_dir="${XDG_DATA_HOME:-$HOME/.local/share}/x-agents/hunter-venv"
if [ ! -x "$env_dir/bin/python" ]; then python3 -m venv "$env_dir"; fi
"$env_dir/bin/python" -m pip install --disable-pip-version-check -q -r requirements.txt
exec "$env_dir/bin/python" hunter_gui.py
