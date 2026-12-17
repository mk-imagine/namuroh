# The single-page app (ADR 0018): Preact with preact-iso, in TypeScript,
# built by Vite, its build-time routes pre-rendered, and served as static
# files by Caddy's stock image. Build context: this folder, with each contract
# it calls as a named context, contract-<service> (ADR 0012's pattern):
# contract-whoami=contracts/whoami, contract-pages=contracts/pages. Stages:
#   deps     every package, from the lockfile
#   gen      each contract's TypeScript types (ADR 0008's settings), never
#            committed: the build always generates them
#   test     tsc against the generated types, and the pages contract's
#            reserved slugs against the app's routes (check-reserved.ts)
#   build    the bundle, the server-side bundle, and the pre-rendered files
#   runtime  the last (default) stage: Caddy serving dist/
FROM node:26-trixie-slim@sha256:d1bc497dd8ceb2b022365a924f667bca16d1cfe64079911ede70f426a8346818 AS deps
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --ignore-scripts --no-audit --no-fund --loglevel=error
ENV PATH=/app/node_modules/.bin:$PATH

# ADR 0008: closed interfaces, and the $defs the root schema doesn't refer to.
FROM deps AS gen
COPY --from=contract-whoami contract.json /contracts/whoami.json
COPY --from=contract-pages contract.json /contracts/pages.json
RUN mkdir -p /gen && for c in whoami pages; do \
      json2ts --input /contracts/$c.json --output /gen/$c.ts --unreachableDefinitions --additionalProperties false \
      || exit 1; done

FROM deps AS test
COPY . .
COPY --from=gen /gen/ src/contract/
COPY --from=gen /contracts/pages.json /contracts/pages.json
RUN tsc -p tsconfig.json && node check-reserved.ts /contracts/pages.json

# After the type check, so no image is built from code that fails it.
FROM test AS build
RUN vite build \
 && vite build --ssr src/prerender.tsx --outDir dist-ssr \
 && node prerender.mjs

# The proxy's own base (services/proxy), pinned by digest. Listens on 8080.
FROM caddy:2.11.9-alpine@sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0 AS runtime
COPY Caddyfile /etc/caddy/Caddyfile
COPY --from=build /app/dist/ /srv/
USER nobody
EXPOSE 8080
