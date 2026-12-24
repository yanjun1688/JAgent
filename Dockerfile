FROM node:22-alpine AS ui-builder
WORKDIR /app/ui-admin
COPY ui-admin/package.json ui-admin/package-lock.json ./
RUN npm ci
COPY ui-admin/ ./
RUN npm run build

FROM python:3.11-slim AS runtime
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    JAGENT_HOST=0.0.0.0 \
    JAGENT_PORT=8021 \
    JAGENT_PES_DATA_DIR=/app/data/pes

RUN pip install --no-cache-dir uv

COPY pyproject.toml uv.lock README.md ./
COPY src/ ./src/
RUN uv sync --frozen --no-dev

COPY --from=ui-builder /app/ui-admin/dist ./ui-admin/dist

EXPOSE 8021
CMD ["uv", "run", "--no-sync", "python", "-m", "jagent.pes"]
