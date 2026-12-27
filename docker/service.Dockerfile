# One parametrised Dockerfile for all Python services.
# Build context = repo root:  docker build -f docker/service.Dockerfile --build-arg SERVICE_NAME=llm-service .
# Build scripts use each service's Dockerfile. For manual ingestion builds also
# pass --build-arg SERVICE_BASE=kls3/ocr-secure:20261201-png-jpeg.
ARG SERVICE_BASE=kls3/python-secure:3.12.16-expat2.11.0-kls1
FROM ${SERVICE_BASE}

ARG SERVICE_NAME
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app \
    SERVICE_NAME=${SERVICE_NAME}

WORKDIR /app

# Require the minimal OCR base instead of restoring vulnerable optional libraries.
RUN if [ "$SERVICE_NAME" = "ingestion-service" ]; then \
      test -x /usr/local/bin/tesseract && tesseract --list-langs; \
    fi

# Dependencies first (better layer caching)
COPY shared/requirements.txt /tmp/shared-requirements.txt
COPY services/${SERVICE_NAME}/requirements.txt /tmp/service-requirements.txt
RUN pip install --no-cache-dir -r /tmp/shared-requirements.txt -r /tmp/service-requirements.txt

COPY shared /app/shared
COPY services/${SERVICE_NAME}/app /app/app

RUN useradd --create-home appuser && chown -R appuser /app
USER appuser

EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s --start-period=15s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/ready', timeout=2)"

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
