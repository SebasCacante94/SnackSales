#!/bin/sh
# Entrypoint for the runtime (production) image.
# Runs database migrations and then hands off to the process (gunicorn by
# default, via CMD/"$@"). Static files are generated during the image build,
# so this script never mutates the static volume at start-up.
set -e

echo "Applying database migrations..."
python manage.py migrate --noinput

echo "Starting: $*"
exec "$@"
