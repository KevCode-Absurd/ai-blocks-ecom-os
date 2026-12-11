FROM python:3.11-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8767

COPY pyproject.toml README.md ./
COPY core ./core
COPY agents ./agents
COPY knowledge ./knowledge
COPY clients/example-brand ./clients/example-brand
COPY deploy/azure/startup.sh ./deploy/azure/startup.sh

RUN pip install --no-cache-dir -e . "mcp>=1.9" && chmod +x ./deploy/azure/startup.sh

EXPOSE 8767
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:' + __import__('os').environ.get('PORT', '8767') + '/healthz', timeout=3)"

ENTRYPOINT ["./deploy/azure/startup.sh"]
