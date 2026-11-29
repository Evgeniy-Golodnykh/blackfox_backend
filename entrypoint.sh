#!/bin/sh

# Create a log file
touch /var/log/cron.log

# Copy environment variables
printenv | grep -Ev 'BASHOPTS|BASH_VERSINFO|EUID|PPID|SHELLOPTS|UID|LANG|PWD|GPG_KEY|_=' >> /etc/environment

# Add jobs to crontab
python manage.py crontab remove
python manage.py crontab add

# Start cron service
service cron start

# Start BlackFox project
# Several worker processes: without --workers gunicorn runs one, and every
# request of every user waits in a single queue — the app's 8–12 requests
# at start included, plus any slow call to FatSecret or Telegram made inside
# a request. Plain processes, no threads: some libraries here aren't
# thread-safe (drf-spectacular failed under gthread). Overridable via env.
exec gunicorn blackfox.wsgi:application --bind 0:8000 \
    --workers "${GUNICORN_WORKERS:-4}" \
    --timeout "${GUNICORN_TIMEOUT:-60}"
