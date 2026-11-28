FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8080 \
    LLM_PROVIDER=gemini \
    SLACK_PROVIDER=slack \
    GEMINI_MODEL=gemini-4-hydrogen \
    SLACK_CHANNEL_ID=YOUR_SLACK_CHANNEL_ID \
    SYNC_PROCESSING=true \
    STORE_TRANSCRIPT=false \
    DATABASE_PATH=/tmp/phago_agent.db \
    TEMP_UPLOAD_DIR=/tmp/phago_uploads

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

RUN useradd --create-home --shell /usr/sbin/nologin appuser \
    && mkdir -p /tmp/phago_uploads \
    && chown -R appuser:appuser /app /tmp/phago_uploads

USER appuser

EXPOSE 8080

CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8080}"]
