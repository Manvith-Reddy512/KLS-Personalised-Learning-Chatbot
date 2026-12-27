# Service-specific build entrypoint. Build from the repository root:
# docker build -f services/ingestion-service/Dockerfile .
FROM kls3/ocr-secure:20261201-png-jpeg

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app
WORKDIR /app

COPY shared/requirements.txt /tmp/shared-requirements.txt
COPY services/ingestion-service/requirements.txt /tmp/service-requirements.txt
RUN pip install --no-cache-dir -r /tmp/shared-requirements.txt -r /tmp/service-requirements.txt

COPY shared /app/shared
COPY services/ingestion-service/app /app/app
RUN useradd --create-home appuser && chown -R appuser /app
USER appuser

EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s --start-period=15s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/ready', timeout=2)"
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
