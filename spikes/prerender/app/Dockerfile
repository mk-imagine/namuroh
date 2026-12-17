# The spike's app (#195): one build, two images from the same commit, so the
# renderer and the app's server always agree on components and asset names.
#   build    type-check, check the reserved slugs, bundle, pre-render the shells
#   render   Node and the server-side bundle: writes the published files
#   runtime  (default) Caddy's stock image, serving dist/ and the published files
# Build context: this folder, with the pages contract as the named context
# "contract" (ADR 0012's pattern).
FROM node:26-trixie-slim@sha256:d1bc497dd8ceb2b022365a924f667bca16d1cfe64079911ede70f426a8346818 AS deps
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --ignore-scripts --no-audit --no-fund --loglevel=error
ENV PATH=/app/node_modules/.bin:$PATH

FROM deps AS build
# Stands in for a new release's code (vite.config.ts).
ARG RELEASE=v1
COPY . .
COPY --from=contract contract.json contract.json
RUN tsc -p . \
 && node check-reserved.ts contract.json \
 && RELEASE=$RELEASE vite build \
 && vite build --ssr src/prerender.tsx --outDir dist-ssr \
 && tsc -p render \
 && node prerender.mjs

FROM node:26-trixie-slim@sha256:d1bc497dd8ceb2b022365a924f667bca16d1cfe64079911ede70f426a8346818 AS render
WORKDIR /app
COPY --from=build /app/package.json ./
COPY --from=build /app/contract.json /app/template.html ./
COPY --from=build /app/dist/ dist/
COPY --from=build /app/dist-ssr/ dist-ssr/
COPY --from=build /app/render/server.ts render/
# A new named volume takes this folder's owner, so the renderer can write it.
RUN mkdir /published && chown node:node /published
USER node
CMD ["node", "render/server.ts"]

FROM caddy:2.11.9-alpine@sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0
COPY Caddyfile /etc/caddy/Caddyfile
COPY --from=build /app/dist/ /srv/
USER nobody
