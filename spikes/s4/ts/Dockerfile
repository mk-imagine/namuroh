# syntax=docker/dockerfile:1
FROM node:24-trixie-slim AS tools
WORKDIR /tools
COPY tools/package.json tools/package-lock.json ./
RUN npm ci --ignore-scripts --no-audit --no-fund
ENV PATH=/tools/node_modules/.bin:$PATH

FROM tools AS gen
COPY --from=contract . /contract
# Types are closed unless the schema says otherwise, so a typo in an object literal is an error.
RUN mkdir -p /gen && json2ts --input /contract/contract.json --output /gen/contract.ts --unreachableDefinitions --additionalProperties false

FROM scratch AS gen-out
COPY --from=gen /gen/ /

FROM tools AS build
WORKDIR /src
COPY package.json tsconfig.json caller.ts ./
COPY --from=gen /gen/contract.ts gen/contract.ts
RUN tsc -p tsconfig.json

FROM node:24-trixie-slim
WORKDIR /app
COPY --from=build /src/package.json /src/caller.ts ./
COPY --from=build /src/gen ./gen
USER node
CMD ["node", "--disable-warning=ExperimentalWarning", "caller.ts"]
