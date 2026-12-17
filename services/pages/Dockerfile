# The pages service (Phase 2, Stage 2), TypeScript's first service. Build
# context: this folder, with contracts/pages as the named context "contract"
# (ADR 0012). Node runs the .ts files directly (type stripping); tsc only
# checks them. Stages:
#   deps           every package, from the lockfile (types, generator, tsc)
#   gen, gen-out   the contract's types (ADR 0008's TypeScript settings); the
#                  contracts check (tools/contracts/check.sh) compares them
#                  with the committed contract/contract.ts
#   test           tsc against the freshly generated types, never the
#                  committed copy, then the unit tests
#   test-db        the database tests, run by test-db.sh
#   runtime        the last (default) stage, with the runtime packages only
FROM node:26-trixie-slim@sha256:d1bc497dd8ceb2b022365a924f667bca16d1cfe64079911ede70f426a8346818 AS deps
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --ignore-scripts --no-audit --no-fund --loglevel=error
ENV PATH=/app/node_modules/.bin:$PATH

# ADR 0008: closed interfaces, so a typo in an object literal fails the check;
# the $defs, which the root schema doesn't refer to.
FROM deps AS gen
COPY --from=contract contract.json /contract/contract.json
RUN mkdir -p /gen/contract && json2ts --input /contract/contract.json --output /gen/contract/contract.ts \
      --unreachableDefinitions --additionalProperties false

FROM scratch AS gen-out
COPY --from=gen /gen/ /

FROM deps AS test
COPY tsconfig.json ./
COPY src/ src/
COPY test/ test/
COPY test-db/ test-db/
COPY --from=gen /gen/contract/contract.ts contract/contract.ts
COPY --from=contract contract.json contract/contract.json
RUN tsc -p tsconfig.json && node --test --test-reporter=spec test/

FROM test AS test-db
ENTRYPOINT ["node", "--test", "--test-reporter=spec", "--test-concurrency=1", "test-db/"]

# Runtime packages only: jose, oracledb (thin, no Instant Client), ajv and
# ajv-formats. --ignore-scripts: none of them needs an install script.
FROM node:26-trixie-slim@sha256:d1bc497dd8ceb2b022365a924f667bca16d1cfe64079911ede70f426a8346818 AS runtime
ENV NODE_ENV=production
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --omit=dev --ignore-scripts --no-audit --no-fund --loglevel=error && npm cache clean --force
COPY --from=test /app/src/ src/
COPY --from=test /app/contract/ contract/
USER node
EXPOSE 8080
ENTRYPOINT ["node", "src/main.ts"]
