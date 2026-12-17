# The TypeScript service spike (#39, #44, #48): whoami's contract served by
# Node, as the pages service would be. Build context: this folder, with
# contracts/whoami as the named context "contract" (ADR 0012's pattern).
# Stages:
#   deps      every package, from the lockfile (types, generator, tsc included)
#   gen, gen-out  the contract's types (ADR 0008's TypeScript settings)
#   check     tsc against the generated types, never the committed copy
#   runtime   the last (default) stage: Node runs the .ts files directly
#             (type stripping), with the runtime packages only
FROM node:26-trixie-slim@sha256:d1bc497dd8ceb2b022365a924f667bca16d1cfe64079911ede70f426a8346818 AS deps
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --ignore-scripts --no-audit --no-fund --loglevel=error
ENV PATH=/app/node_modules/.bin:$PATH

# ADR 0008: closed interfaces, so a typo in an object literal fails the check;
# the $defs, which the root schema doesn't refer to.
FROM deps AS gen
COPY --from=contract contract.json /contract/contract.json
RUN mkdir -p /gen && json2ts --input /contract/contract.json --output /gen/contract.ts \
      --unreachableDefinitions --additionalProperties false

FROM scratch AS gen-out
COPY --from=gen /gen/ /

FROM deps AS check
COPY tsconfig.json ./
COPY src/ src/
COPY check/ check/
COPY --from=gen /gen/contract.ts gen/contract.ts
RUN tsc -p tsconfig.json

# Runtime packages only: jose, oracledb (thin, no Instant Client), ajv and
# ajv-formats. --ignore-scripts: none of them needs an install script.
FROM node:26-trixie-slim@sha256:d1bc497dd8ceb2b022365a924f667bca16d1cfe64079911ede70f426a8346818 AS runtime
ENV NODE_ENV=production
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --omit=dev --ignore-scripts --no-audit --no-fund --loglevel=error && npm cache clean --force
COPY --from=check /app/src/ src/
COPY --from=check /app/gen/ gen/
COPY --from=contract contract.json contract/contract.json
USER node
EXPOSE 8080
ENTRYPOINT ["node", "src/main.ts"]
