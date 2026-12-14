#!/usr/bin/env bash
set -eu
cd "$(dirname "$0")"
umask 077
echo 'Hướng dẫn Hunter: https://github.com/www-donghanhcungban-org/X-Agents/blob/main/HUONG-DAN-HUNTER.md'
if ! python3 -c 'import tkinter, ensurepip' >/dev/null 2>&1 || ! command -v openssl >/dev/null || ! command -v ssh-keygen >/dev/null; then
    if command -v apt-get >/dev/null; then
        printf '%s' 'Hunter cần Python, Tk, venv, OpenSSL và SSH. Cài các gói này bằng apt? [y/N] '
        read -r install_choice
        case "$install_choice" in
            y|Y) sudo apt-get update && sudo apt-get install -y python3 python3-tk python3-venv openssl openssh-client ;;
            *) exit 1 ;;
        esac
    else
        echo 'Cài Python 3 có Tk và venv, OpenSSL và ssh-keygen, rồi mở lại Hunter.'
        exit 1
    fi
fi
if [[ "$(uname -s)" == Linux && -z "${DISPLAY:-}" ]]; then
    echo 'Hunter cần phiên đồ họa. Trên Windows, chạy wsl --update rồi mở lại Hunter.cmd.'
    exit 1
fi
env_dir="${XDG_DATA_HOME:-$HOME/.local/share}/x-agents/hunter-venv"
if [ ! -x "$env_dir/bin/python" ]; then python3 -m venv "$env_dir"; fi
if ! cmp -s requirements.txt "$env_dir/hunter-requirements.txt" || ! "$env_dir/bin/python" -c 'import oci' >/dev/null 2>&1; then
    echo 'Đang chuẩn bị thư viện Hunter cho máy này…'
    "$env_dir/bin/python" -m pip install --disable-pip-version-check -q -r requirements.txt
    cp requirements.txt "$env_dir/hunter-requirements.txt"
fi
echo 'Đang mở Hunter và kiểm tra kết nối OCI…'
exec "$env_dir/bin/python" hunter_gui.py
