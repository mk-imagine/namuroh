# The single-page app (ADR 0018): Preact with preact-iso, in TypeScript,
# built by Vite, its build-time routes pre-rendered, and served as static
# files by Caddy's stock image. Build context: this folder, with each contract
# it calls as a named context, contract-<service> (ADR 0012's pattern):
# contract-whoami=contracts/whoami, and the same for pages, quakes and
# lottery. Stages:
#   deps     every package, from the lockfile
#   gen      each contract's TypeScript types (ADR 0008's settings), never
#            committed: the build always generates them
#   test     tsc against the generated types (the app and the renderer),
#            the pages contract's reserved slugs against the app's routes
#            (check-reserved.ts), and the renderer's unit tests
#   build    the bundle, the server-side bundle, the pre-rendered files, and
#            a Brotli and a gzip copy of each (compress.mjs)
#   render   the renderer, app-render (ADR 0019): Node, the server-side
#            bundle and render/server.ts, writing published pages' files
#   runtime  the last (default) stage: Caddy serving dist/ and those files
# Both images come from this one build, so they agree on components,
# template and asset names; tools/release/images.json releases them together.
FROM node:26-trixie-slim@sha256:a74d637856659a6f5bb7e8e815a0c9c0be1901711ae0d0279c1e8a53e8d0c27e AS deps
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --ignore-scripts --no-audit --no-fund --loglevel=error
ENV PATH=/app/node_modules/.bin:$PATH

# ADR 0008: closed interfaces, and the $defs the root schema doesn't refer to.
FROM deps AS gen
COPY --from=contract-whoami contract.json /contracts/whoami.json
COPY --from=contract-pages contract.json /contracts/pages.json
COPY --from=contract-quakes contract.json /contracts/quakes.json
COPY --from=contract-lottery contract.json /contracts/lottery.json
RUN mkdir -p /gen && for c in whoami pages quakes lottery; do \
      json2ts --input /contracts/$c.json --output /gen/$c.ts --unreachableDefinitions --additionalProperties false \
      || exit 1; done

FROM deps AS test
COPY . .
COPY --from=gen /gen/ src/contract/
COPY --from=gen /contracts/pages.json /contracts/quakes.json /contracts/lottery.json /contracts/
RUN tsc -p tsconfig.json && tsc -p render && tsc -p test && node check-reserved.ts /contracts/pages.json \
 && CONTRACT=/contracts/pages.json QUAKES_CONTRACT=/contracts/quakes.json LOTTERY_CONTRACT=/contracts/lottery.json node --test --test-reporter=spec render/ test/

# After the type check, so no image is built from code that fails it.
FROM test AS build
RUN vite build \
 && vite build --ssr src/prerender.tsx --outDir dist-ssr \
 && node prerender.mjs \
 && node compress.mjs dist

# Node runs render/server.ts directly (type stripping); the server-side
# bundle carries the components' dependencies. node_modules holds the
# runtime packages for render/check.ts, Ajv and ajv-formats (ADR 0008,
# rule 3), with the others in package.json's dependencies, which the bundle
# already carries; --ignore-scripts: none of them needs an install script. The volume's mount
# point is node's (uid 1000), as is the app's server's (below), so a new
# volume is the renderer's to write whichever container mounts it first.
FROM node:26-trixie-slim@sha256:a74d637856659a6f5bb7e8e815a0c9c0be1901711ae0d0279c1e8a53e8d0c27e AS render
ENV NODE_ENV=production
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --omit=dev --ignore-scripts --no-audit --no-fund --loglevel=error && npm cache clean --force
COPY --from=build /app/dist/ dist/
COPY --from=build /app/dist-ssr/ dist-ssr/
COPY --from=build /app/template.html ./
COPY --from=build /contracts/pages.json contract.json
COPY --from=build /app/render/server.ts /app/render/check.ts render/
RUN mkdir /published && chown node:node /published
USER node
EXPOSE 8080
ENTRYPOINT ["node", "render/server.ts"]

# The proxy's own base (services/proxy), pinned by digest. Listens on 8080.
# The published volume is mounted read-only at /srv/_published.
FROM caddy:2.11.9-alpine@sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0 AS runtime
COPY Caddyfile /etc/caddy/Caddyfile
COPY --from=build /app/dist/ /srv/
RUN mkdir /srv/_published && chown 1000:1000 /srv/_published
USER nobody
EXPOSE 8080
