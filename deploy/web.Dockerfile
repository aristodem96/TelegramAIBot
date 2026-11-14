# The panel (Vite build) served by nginx, which also terminates TLS and proxies /api to the backend.
# Build context: the repository root (`docker build -f deploy/web.Dockerfile .`).
FROM node:20-alpine AS build
WORKDIR /app
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
# The live API of the site: the build writes the real tariffs into the prerendered pages (the snapshot in
# frontend/scripts/plans.fallback.json is used when it does not answer).
ARG PRERENDER_PLANS_URL=
ENV PRERENDER_PLANS_URL=$PRERENDER_PLANS_URL
COPY frontend/ ./
RUN npm run build

FROM nginx:1.27-alpine
# The official image renders /etc/nginx/templates/*.template with the container's environment (DOMAIN) on start.
COPY deploy/nginx/default.conf.template /etc/nginx/templates/default.conf.template
COPY deploy/nginx/nginx.conf /etc/nginx/nginx.conf
COPY deploy/nginx/proxy_api.conf /etc/nginx/proxy_api.conf
COPY deploy/nginx/security_headers.conf /etc/nginx/security_headers.conf
COPY deploy/nginx/public_page.conf /etc/nginx/public_page.conf
COPY deploy/nginx/docker-entrypoint-reload.sh /docker-entrypoint.d/40-reload-certs.sh
RUN chmod +x /docker-entrypoint.d/40-reload-certs.sh
COPY --from=build /app/dist /usr/share/nginx/html
