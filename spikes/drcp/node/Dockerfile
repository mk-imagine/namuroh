FROM node:24-slim
WORKDIR /app
RUN npm install --no-audit --no-fund oracledb@6 && npm ls oracledb
COPY main.js .
ENTRYPOINT ["node", "main.js"]
