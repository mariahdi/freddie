#!/usr/bin/env bash
# Render build step: install deps + collect static files only.
# Do NOT run migrations here: build containers may not have private DB DNS.
set -o errexit

pip install -r requirements.txt
python manage.py collectstatic --no-input
