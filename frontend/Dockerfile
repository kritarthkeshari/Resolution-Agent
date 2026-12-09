# frontend/Dockerfile — FRONTEND image for the Decision-Making Resolution Agent.
# Author: Kritarth Keshari
#
# Multi-stage build:
#   1. "build" — Node compiles the React console into static files (dist/).
#   2. nginx   — serves those files and reverse-proxies /api to the backend
#                image. Node and node_modules never reach the final image.
#
# Build context is this folder:
#   docker build -t resolution-frontend ./frontend
#
# The backend address is set at container start (no rebuild needed):
#   BACKEND_URL   default http://backend:5000  (the compose service name)

# ---------------------------------------------------------------------------
# Stage 1 — build the React app
# ---------------------------------------------------------------------------
FROM node:20-alpine AS build
WORKDIR /build

# Install deps first (cached layer: only re-runs when the lock file changes).
COPY package.json package-lock.json ./
RUN npm ci

# Then copy the source and build (tsc -b && vite build -> dist/).
COPY . .
RUN npm run build

# ---------------------------------------------------------------------------
# Stage 2 — nginx (unprivileged variant: runs as non-root, listens on 8080)
# ---------------------------------------------------------------------------
FROM nginxinc/nginx-unprivileged:1.27-alpine

ENV BACKEND_URL=http://backend:5000

# The official entrypoint renders templates/*.template into conf.d/ at start,
# substituting only variables that are set in the environment (BACKEND_URL),
# so nginx's own $uri / $host variables are left intact.
COPY nginx.conf.template /etc/nginx/templates/default.conf.template
COPY --from=build /build/dist /usr/share/nginx/html

EXPOSE 8080

HEALTHCHECK --interval=15s --timeout=5s --start-period=5s --retries=3 \
    CMD wget -q -O /dev/null http://127.0.0.1:8080/healthz || exit 1
