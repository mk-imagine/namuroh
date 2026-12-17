# Stands in for the pages service (#195). Build context: this folder, with
# the pages contract as the named context "contract".
FROM node:26-trixie-slim@sha256:d1bc497dd8ceb2b022365a924f667bca16d1cfe64079911ede70f426a8346818
WORKDIR /app
COPY --from=contract contract.json ./
COPY server.ts ./
USER node
CMD ["node", "server.ts"]
