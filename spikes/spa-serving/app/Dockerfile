# The spike's app (#194): Preact with preact-iso, built by Vite, pre-rendered
# at build time, and served as static files by Caddy.
#   gen      whoami's TypeScript types from its contract (ADR 0008)
#   build    type-check, bundle, pre-render
#   runtime  Caddy's stock image, serving dist/
FROM node:24-trixie-slim@sha256:dba4ec110a0d6a2f5c030319586a231e634325e344b80577e25f9cbf303aa6f7 AS deps
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --no-fund --no-audit

FROM deps AS gen
COPY --from=contract contract.json /contract/contract.json
RUN mkdir -p /gen/src/contract && npx json2ts --additionalProperties false --unreachableDefinitions \
      -i /contract/contract.json -o /gen/src/contract/whoami.ts

FROM deps AS build
COPY . .
COPY --from=gen /gen/src/contract/ src/contract/
RUN npx tsc -p . \
 && npx vite build \
 && npx vite build --ssr src/prerender.tsx --outDir dist-ssr \
 && node prerender.mjs

FROM caddy:2.11.9-alpine@sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0
COPY Caddyfile /etc/caddy/Caddyfile
COPY --from=build /app/dist/ /srv/
USER nobody
