# syntax=docker/dockerfile:1
#
# Frontend image (ADR-001, ADR-004, issue #28). Build context: ./frontend
#
#   docker build -t doctorholiday-frontend frontend \
#     --build-arg VERSION=$(cat VERSION.txt) --build-arg REVISION=$(git rev-parse HEAD)
#
# Stage 1 builds the static SPA with Node, stage 2 serves it with nginx-unprivileged. The runtime
# image contains no Node, no npm and no sources, only nginx and the built files. It runs under
# the Kubernetes security context of the brief (§4c): non-root user, read-only root filesystem,
# no capabilities, port 8080. Base images are pinned by digest; Dependabot proposes updates (#46).

# Base images are written out in each FROM line (tag + digest), not behind ARGs, so Dependabot
# can update them (#46). Resolved on 2026-11-11: node 22.22 (the project needs Node >= 22.13,
# see package.json) and nginx-unprivileged `alpine` (mainline nginx 1.31, ADR-001). The 1.28 stable
# line was rejected: its nginx package has open HIGH/CRITICAL findings without a fix in that repo.

FROM node:22.23-alpine@sha256:4e5e4d771c83a7427bf92fa7706b43a3bb0e0374ff2583319a4af2e46e05e694 AS build
WORKDIR /app
# Layer 1: dependencies from the lockfile. `npm ci` installs exactly package-lock.json (with
# integrity hashes) and fails if package.json and the lockfile disagree. --ignore-scripts: no
# install scripts of third-party packages run during the build.
COPY package.json package-lock.json .npmrc ./
RUN npm ci --ignore-scripts

# Layer 2: sources. `npm run build` type-checks and runs vite build; sourcemaps are off (vite.config.ts).
COPY . .
RUN npm run build

FROM nginxinc/nginx-unprivileged:alpine@sha256:b5047b9b76845eac124358373c6852377c52e4b05834a47647e955dd91cb8f1e AS runtime
ARG VERSION=0.0.0-dev
ARG REVISION=unknown
LABEL org.opencontainers.image.title="doctorholiday-frontend" \
      org.opencontainers.image.description="Doctor Holiday single-page application (React) on nginx" \
      org.opencontainers.image.source="https://github.com/jankrus/doctorholiday" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.revision="${REVISION}"

# apk upgrade: take the security fixes Alpine published after the base image was built (the Trivy
# gate blocks HIGH and CRITICAL findings, brief §3e). It stays here and is removed from the backend
# (#98, D-04): measured on 2026-12-14, every tag of nginx-unprivileged was last built on 2026-10-19
# and carries 10 (`alpine-slim`) to 33 HIGH or CRITICAL findings, the official `nginx:alpine` of
# 2026-12-09 still 3. The exact package versions end up in the SBOM of every build (#32). Needs
# root, so the user is set back right after.
USER root
RUN apk upgrade --no-cache

COPY --chown=0:0 nginx.conf /etc/nginx/nginx.conf
COPY --chown=0:0 security-headers.conf /etc/nginx/security-headers.conf
COPY --from=build --chown=0:0 /app/dist /usr/share/nginx/html

# The image's own user (UID 101) is numeric and non-root; set explicitly so it cannot drift.
USER 101:101
EXPOSE 8080

# Start nginx directly: the image's entrypoint scripts try to rewrite files under /etc/nginx,
# which is read-only here. Probes use GET /healthz (#38).
ENTRYPOINT ["nginx", "-g", "daemon off;"]
