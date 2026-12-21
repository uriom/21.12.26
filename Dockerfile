FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    MPLBACKEND=Agg

WORKDIR /app

# System deps for matplotlib/Pillow wheels are mostly prebuilt; keep image slim.
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml README.md ./
COPY price_alert_bot ./price_alert_bot
COPY alembic.ini ./
COPY migrations ./migrations

RUN pip install --upgrade pip && pip install .

EXPOSE 8000
CMD ["python", "-m", "price_alert_bot.bot.main"]
