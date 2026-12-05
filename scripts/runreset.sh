#!/usr/bin/bash
set -a; source .env; set +a
./reset_db.sh travel_site travelappuser postgres
DJANGO_SETTINGS_MODULE="${DJANGO_SETTINGS_MODULE:-config.settings.dev}" python manage.py migrate
