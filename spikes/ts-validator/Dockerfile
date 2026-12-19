# Issue #48's spike (throwaway): what the generated TypeScript types let
# through at a trust boundary, what Ajv refuses, and what Ajv costs in a
# browser bundle. Build context: this folder, with the named contexts
# "pages" (contracts/pages) and "quakes" (spikes/quakes).
FROM node:26-trixie-slim@sha256:d1bc497dd8ceb2b022365a924f667bca16d1cfe64079911ede70f426a8346818 AS deps
WORKDIR /app
COPY package.json ./
RUN npm install --ignore-scripts --no-audit --no-fund --loglevel=error
ENV PATH=/app/node_modules/.bin:$PATH
COPY --from=pages contract.json schemas/pages.json
COPY --from=quakes contract/contract.json schemas/quakes.json
COPY --from=quakes feed.schema.json schemas/feed.json
RUN mkdir -p gen && for c in pages quakes feed; do \
      json2ts --input schemas/$c.json --output gen/$c.ts --unreachableDefinitions --additionalProperties false; done
COPY tsconfig.json ./
COPY src/ src/
RUN tsc -p tsconfig.json
COPY measure.sh ./
