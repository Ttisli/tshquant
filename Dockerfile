# --- frontend build ---
FROM node:22-alpine AS web
WORKDIR /web
COPY web/package*.json ./
RUN npm ci || npm install
COPY web/ ./
RUN npm run build

# --- backend runtime ---
FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY backend/pyproject.toml ./
COPY backend/qlab ./qlab
RUN pip install --no-cache-dir . uvicorn[standard]
COPY --from=web /web/dist ./web/dist
EXPOSE 8000
CMD ["uvicorn", "qlab.api:app", "--host", "0.0.0.0", "--port", "8000"]
