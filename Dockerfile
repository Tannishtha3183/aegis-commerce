FROM python:3.10-slim

# libgomp1 is required at runtime by LightGBM on slim Debian images.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/*

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PORT=8000

WORKDIR /app

COPY requirements-api.txt ./
RUN pip install --upgrade pip && pip install -r requirements-api.txt

COPY config/ ./config/
COPY sql/ ./sql/
COPY src/ ./src/
RUN mkdir -p data

# Build DuckDB warehouse (<1s) and train LightGBM bundle (<0.2s) during image build
# for instantaneous, zero-lag container cold starts.
RUN python src/data_generator.py && python src/traffic_classifier.py

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.getenv(\"PORT\", \"8000\")}/health', timeout=3)"

CMD ["sh", "-c", "uvicorn src.api:app --host 0.0.0.0 --port ${PORT:-8000}"]
