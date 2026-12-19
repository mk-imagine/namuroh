# The contracts check's TypeScript reader (ADR 0008, rule 3): Ajv, at the
# version and settings the TypeScript services use, compiling every
# contract.json in strict mode. A Node image beside the Python validator's,
# since Ajv is JavaScript; check.sh runs both.
FROM node:26-trixie-slim@sha256:d1bc497dd8ceb2b022365a924f667bca16d1cfe64079911ede70f426a8346818
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --omit=dev --ignore-scripts --no-audit --no-fund --loglevel=error
COPY strict.mjs .
USER node
ENTRYPOINT ["node", "/app/strict.mjs"]
CMD ["/contracts"]
