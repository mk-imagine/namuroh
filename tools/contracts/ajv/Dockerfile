# The contracts check's TypeScript reader (ADR 0008, rule 3): Ajv, at the
# version and settings the TypeScript services use, compiling every
# contract.json in strict mode. A Node image beside the Python validator's,
# since Ajv is JavaScript; check.sh runs both.
FROM node:26-trixie-slim@sha256:a74d637856659a6f5bb7e8e815a0c9c0be1901711ae0d0279c1e8a53e8d0c27e
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --omit=dev --ignore-scripts --no-audit --no-fund --loglevel=error
COPY strict.mjs .
USER node
ENTRYPOINT ["node", "/app/strict.mjs"]
CMD ["/contracts"]
