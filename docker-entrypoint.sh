#!/bin/sh
# Migrate the database before serving, so upgrading the image is all it takes.
set -e

alembic upgrade head
exec uvicorn app.main:app --host 0.0.0.0 --port 8000
