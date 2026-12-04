FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORTAL_HOST=127.0.0.1 \
    PORTAL_PORT=8001 \
    PORTAL_BASE_URL=http://127.0.0.1:8001 \
    DEMO_CAPTCHA_MODE=solver \
    PLAYWRIGHT_HEADED=false

WORKDIR /app

# libatomic1 is required by Playwright's bundled Node.js driver on python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends \
    libatomic1 \
    ca-certificates

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r /app/requirements.txt \
    && python -m playwright install chromium --only-shell --with-deps --no-progress \
    && rm -rf /var/lib/apt/lists/*

COPY . /app

EXPOSE 8000

CMD ["python", "scripts/start_render.py"]
