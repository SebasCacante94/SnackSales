#!/bin/sh
# Entrypoint for the runtime (production) image.
# Runs database migrations and collects static files before handing off
# to the actual process (gunicorn by default, via CMD/"$@").
set -e

echo "Applying database migrations..."
python manage.py migrate --noinput

echo "Collecting static files..."
python manage.py collectstatic --noinput --clear

echo "Starting: $*"
exec "$@"