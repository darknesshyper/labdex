# --- UI ---
FROM node:22-alpine AS ui
WORKDIR /ui
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# --- App ---
FROM python:3.13-slim
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
WORKDIR /app
COPY backend/pyproject.toml backend/uv.lock ./backend/
RUN cd backend && uv sync --frozen --no-dev --no-install-project
COPY backend/ ./backend/
COPY demo/ ./demo/
COPY --from=ui /ui/build ./frontend/build
RUN useradd --system --uid 1000 labdex && mkdir /data && chown labdex /data
USER labdex
ENV LABDEX_DATA_DIR=/data LABDEX_CONFIG_FILE=/data/config.yaml PATH="/app/backend/.venv/bin:$PATH"
WORKDIR /app/backend
EXPOSE 8000
HEALTHCHECK CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/api/health')"
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
