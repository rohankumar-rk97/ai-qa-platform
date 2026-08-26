FROM python:3.12-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN apt-get update && apt-get install -y --no-install-recommends git nodejs npm \
    && npm install -g @playwright/mcp@latest \
    && rm -rf /var/lib/apt/lists/*
RUN useradd --create-home --uid 10001 appuser
WORKDIR /app
# Trust roots for environments behind a TLS-inspecting proxy; empty by default.
COPY docker/certs/ /usr/local/share/ca-certificates/
RUN update-ca-certificates
ENV SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt \
    REQUESTS_CA_BUNDLE=/etc/ssl/certs/ca-certificates.crt \
    PIP_CERT=/etc/ssl/certs/ca-certificates.crt \
    NODE_EXTRA_CA_CERTS=/etc/ssl/certs/ca-certificates.crt
COPY pyproject.toml README.md ./
COPY backend ./backend
COPY config ./config
COPY alembic.ini ./
COPY migrations ./migrations
RUN python -m pip install --no-cache-dir --upgrade pip \
    && python -m pip install --no-cache-dir . \
    && python -m pip install --no-cache-dir pytest pytest-xdist ruff playwright
# Install Playwright system dependencies and Chromium browser (requires root).
# NODE_EXTRA_CA_CERTS is set above so the download trusts the proxy CA.
RUN npx playwright install-deps chromium \
    && python -m playwright install chromium
RUN mkdir -p /data/workspaces && chown -R appuser:appuser /data
USER appuser
RUN git config --global user.email "rohan.kumar@tbo.com" \
    && git config --global user.name "Rohan Kumar"
EXPOSE 8000
CMD ["uvicorn", "backend.app.main:app", "--host", "0.0.0.0", "--port", "8000"]
