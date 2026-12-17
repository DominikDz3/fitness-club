FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    SERVICE_PORT=8104

WORKDIR /app

# najpierw same zależności - ta warstwa zostaje w cache, dopóki requirements.txt się nie zmieni
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

# użytkownik bez uprawnień root; /data to miejsce na bazę SQLite (montowany wolumen)
RUN adduser --disabled-password --gecos "" appuser \
    && mkdir -p /data && chown -R appuser:appuser /app /data
USER appuser

EXPOSE 8104

# 0.0.0.0 - nasłuch na wszystkich interfejsach kontenera, port ze zmiennej SERVICE_PORT
CMD ["sh", "-c", "exec python -m uvicorn app.main:app --host 0.0.0.0 --port ${SERVICE_PORT}"]
