FROM mcr.microsoft.com/playwright/python:v1.49.1-noble

# Set environment variables
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HEADLESS=true \
    WA_PROFILE_DIR=/data/whatsapp-profile \
    CSV_PATH=/data/whatsapp_numbers.csv \
    STATE_PATH=/data/state.json \
    LOG_PATH=/data/app.log \
    SCREENSHOT_DIR=/data/screenshots \
    PORT=8000

WORKDIR /app

# Install dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application source code
COPY app ./app
COPY run.py .

# Create /data directory for persistent volume and grant permissions
RUN mkdir -p /data/whatsapp-profile /data/screenshots && \
    chmod -R 777 /data

VOLUME ["/data"]

EXPOSE 8000

CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
