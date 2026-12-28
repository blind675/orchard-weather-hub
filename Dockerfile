FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    ORCHARD_CONFIG=/app/config.example.yaml \
    ORCHARD_DATABASE_PATH=/data/orchard_weather.sqlite3 \
    ORCHARD_RAW_RESPONSE_DIR=/data/raw-responses

WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt \
    && useradd --create-home --uid 10001 orchard \
    && mkdir -p /data \
    && chown -R orchard:orchard /app /data

COPY --chown=orchard:orchard orchard_dashboard ./orchard_dashboard
COPY --chown=orchard:orchard static ./static
COPY --chown=orchard:orchard scripts ./scripts
COPY --chown=orchard:orchard config.example.yaml README.md LICENSE ./

USER orchard
EXPOSE 8765
VOLUME ["/data"]
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/api/health', timeout=3)" || exit 1
CMD ["python", "-m", "uvicorn", "orchard_dashboard.app:app", "--host", "0.0.0.0", "--port", "8765"]
