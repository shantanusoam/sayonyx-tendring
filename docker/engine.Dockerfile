# Sayonyx tender engine — stdlib-only Python 3.12 reader. No third-party dependencies to install.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    SAYONYX_DB=/data/tenders.sqlite \
    SAYONYX_FIXTURES=/app/fixtures \
    SAYONYX_PORT=8765 \
    SAYONYX_BIND=0.0.0.0

WORKDIR /app

COPY engine/ /app/engine/
COPY fixtures/ /app/fixtures/
COPY docker/seed.py docker/healthcheck.py docker/engine-entrypoint.sh /app/docker/

RUN chmod +x /app/docker/engine-entrypoint.sh \
 && mkdir -p /data \
 && adduser --system --no-create-home --uid 10001 sayonyx \
 && chown -R sayonyx /data

USER sayonyx
EXPOSE 8765

HEALTHCHECK --interval=15s --timeout=5s --start-period=15s --retries=3 \
  CMD ["python3", "/app/docker/healthcheck.py"]

ENTRYPOINT ["/app/docker/engine-entrypoint.sh"]
