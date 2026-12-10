# As blue's Dockerfile: build the front ends with Node, then one Python image running every server
# process under supervisord (supervisord.conf; on site, deploy/onsite/supervisord.conf). fleetcore and vdabridge join it from S3.

# ── Stage 1: build the front-end apps ────────────────────────────────────────
FROM public.ecr.aws/docker/library/node:22-slim AS frontend-builder

RUN corepack enable pnpm
WORKDIR /app

# Manifests first, so the install layer is cached independently of source changes.
COPY package.json pnpm-workspace.yaml pnpm-lock.yaml ./
COPY frontend/auth/package.json frontend/auth/
COPY frontend/operatorcore/package.json frontend/operatorcore/
COPY frontend/coreadmin/package.json frontend/coreadmin/
COPY frontend/sitecore/package.json frontend/sitecore/
COPY frontend/docscore/package.json frontend/docscore/
RUN pnpm install --frozen-lockfile

COPY frontend/ frontend/
RUN pnpm -r run build

# ── Stage 2: Python runtime ──────────────────────────────────────────────────
FROM public.ecr.aws/docker/library/python:3.12-slim

ENV PYTHONUNBUFFERED=1 PORT=8080

RUN apt-get update && apt-get install -y --no-install-recommends curl supervisor \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt /app/
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY manage.py /app/
COPY fleet/ /app/fleet/
COPY apps/ /app/apps/
COPY --from=frontend-builder /app/staticfiles/ /app/staticfiles/
COPY supervisord.conf /app/supervisord.conf
COPY deploy/onsite/supervisord.conf /app/deploy/onsite/supervisord.conf

WORKDIR /app
RUN DEBUG=False python manage.py collectstatic --noinput

EXPOSE 8080
HEALTHCHECK CMD curl -fs http://127.0.0.1:${PORT}/health/ || exit 1
CMD ["supervisord", "-c", "/app/supervisord.conf"]
