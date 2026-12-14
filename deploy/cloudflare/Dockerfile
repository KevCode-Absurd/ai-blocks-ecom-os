# Cloudflare Containers + Docker image for AI Blocks D2C OS (24/7 Cloud Mode)
# Builds from repository root:
#   docker build -f deploy/cloudflare/Dockerfile -t aiblocks-d2c-os-cloud .
FROM python:3.11-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8767 \
    AIB_HOST=0.0.0.0 \
    AIB_CLIENTS_DIR=/app/clients \
    AIB_TICK_SEC=60

COPY pyproject.toml README.md ./
RUN pip install --no-cache-dir "mcp>=1.9" "faster-whisper>=1.1" "duckdb<2,>=1.1" "dlt[duckdb]<2,>=1.20" "pandas>=2.2" "numpy>=1.26" "openpyxl>=3.1" "pyyaml>=6.0" "cryptography>=42.0" && \
    python -c "from faster_whisper import WhisperModel; WhisperModel('base.en', device='cpu', compute_type='int8')"
RUN pip install --no-cache-dir "httpx>=0.27" "pydantic>=2.7" "jsonschema>=4.22"

COPY core ./core
COPY agents ./agents
COPY knowledge ./knowledge
COPY clients/example-brand ./clients/example-brand

RUN pip install --no-cache-dir --no-deps -e .

EXPOSE 8767
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:' + os.environ.get('PORT', '8767') + '/healthz', timeout=3)"

ENTRYPOINT ["python", "-m", "core.cloud", "run"]
