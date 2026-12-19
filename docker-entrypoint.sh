#!/bin/sh
set -e
# First start: create the database with demo data. Later starts keep the data in the volume.
[ -f "$DATABASE" ] || python seed_data.py
exec gunicorn --bind 0.0.0.0:5000 --workers 2 "app:create_app()"
