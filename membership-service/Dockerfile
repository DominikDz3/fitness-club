FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    SERVICE_PORT=8101

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

RUN adduser --disabled-password --gecos "" appuser \
    && mkdir -p /data && chown -R appuser:appuser /app /data
USER appuser

EXPOSE 8101

CMD ["sh", "-c", "exec python -m uvicorn app.main:app --host 0.0.0.0 --port ${SERVICE_PORT}"]
