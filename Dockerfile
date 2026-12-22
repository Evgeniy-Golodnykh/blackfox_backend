FROM python:3.11-slim

# Telegram cards only need headless rendering. Keep OS dependencies in a
# stable layer so application edits don't invalidate the browser install.
RUN apt-get update -o Acquire::Retries=5 && \
    apt-get install -y --no-install-recommends -o Acquire::Retries=5 \
        cron chromium-headless-shell fonts-liberation && \
    rm -rf /var/lib/apt/lists/* /usr/share/doc/* /var/cache/apt/*
ENV CARD_CHROMIUM_PATH=/usr/bin/chromium-headless-shell \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app
COPY requirements.txt .
RUN python -m pip install --no-cache-dir --no-compile -r requirements.txt && \
    python -m pip check

COPY blackfox/ entrypoint.sh ./
LABEL ru.blackfoxnutrition.service="backend"
ENTRYPOINT ["/bin/sh", "/app/entrypoint.sh"]
