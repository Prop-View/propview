# PV-INFRA-01: bases pinned by tag AND multi-arch index digest (resolved from
# Docker Hub 2026-12-17). Dependabot (docker ecosystem) bumps both together.
FROM node:22.14.0-alpine3.21@sha256:9bef0ef1e268f60627da9ba7d7605e8831d5b56ad07487d24d1aa386336d1944 AS build

WORKDIR /app
COPY dashboard/package.json dashboard/package-lock.json ./
RUN npm ci
COPY dashboard/ ./
ARG VITE_API_URL=http://localhost:8001
ENV VITE_API_URL=${VITE_API_URL}
RUN npm run build

FROM nginx:1.30.9-alpine3.24@sha256:83cc137be6094da4a311e2882a048eb15d463ff06250f4c05dd611d27468bdce
# The CSP's connect-src must name the Admin API origin the bundle was built
# against (PV-APPSEC-01), so it is baked in here from the same build arg.
ARG VITE_API_URL=http://localhost:8001
# PV-INFRA-01: nginx runs as the image's unprivileged `nginx` user (uid 101,
# created by the base image) instead of root. Port 8080 needs no privilege;
# the pid file moves to /tmp and the temp/cache dirs are handed to uid 101.
COPY dashboard/nginx.conf /etc/nginx/conf.d/default.conf
RUN case "$VITE_API_URL" in \
      http://*|https://*) ;; \
      *) echo "VITE_API_URL must be an http(s) URL" >&2; exit 1 ;; \
    esac \
 && case "$VITE_API_URL" in *[\ \;\#\'\"]*) echo "VITE_API_URL contains illegal characters" >&2; exit 1 ;; esac \
 && sed -i "s#__PROPVIEW_API_ORIGIN__#${VITE_API_URL}#g" /etc/nginx/conf.d/default.conf \
 && sed -i -e '/^user /d' -e 's#^pid .*#pid /tmp/nginx.pid;#' /etc/nginx/nginx.conf \
 && chown -R 101:101 /var/cache/nginx
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
  CMD ["wget", "-q", "-O", "/dev/null", "http://127.0.0.1:8080/healthz"]
USER 101:101
