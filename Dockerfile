FROM node:24-slim AS web
WORKDIR /build
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ .
RUN npm run build

FROM python:3.12-slim
WORKDIR /app
RUN useradd --create-home --uid 10001 rakshak
COPY backend/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt
COPY backend/ backend/
COPY knowledge_base/ knowledge_base/
COPY scripts/ scripts/
COPY alembic.ini ./
COPY --from=web /build/dist frontend/dist
RUN mkdir -p /app/var && chown -R rakshak /app/var
USER rakshak
ENV PYTHONPATH=/app/backend RAKSHAK_OCR_ENGINE=none
EXPOSE 8000
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1"]
