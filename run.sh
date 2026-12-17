#!/bin/sh
cd "$(dirname "$0")" || exit 1
python3 -m venv .venv && . .venv/bin/activate && pip install -q -r requirements.txt && python start.py
