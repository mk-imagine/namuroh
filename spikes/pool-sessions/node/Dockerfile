# node-oracledb 26.1.0, thin mode (its default), on Node 24 (LTS).
FROM node:24-bookworm-slim@sha256:115c0283a4266dd3efe6c0cd3841738842d8fd66fb8b4fd2eebbaee2ff7d27b8
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --ignore-scripts --no-audit --no-fund
COPY pools.js .
USER node
ENTRYPOINT ["node", "pools.js"]
