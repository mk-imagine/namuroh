# The Python service spike (Stage 4, #201): a placeholder contract served by
# Python, two ways. Build context: this folder, with contract/ as the named
# context "contract" (ADR 0012's pattern):
#   docker build --build-context contract=spikes/py-service/contract --target stdlib spikes/py-service
# Stages:
#   tools, gen, gen-out  the contract's types, msgspec Structs from
#                        datamodel-code-generator 0.111.0 (ADR 0008's Python row)
#   deps-stdlib, deps-starlette  each candidate's packages, from hashes
#   stdlib     candidate A: Python's own http.server, threads, the sync pool
#   starlette  candidate B: Starlette on uvicorn, asyncio, the async pool
#   check      the offline checks (check/): hostile inputs against the
#              validators, and the key cache against a counting key server
# Every image a stage runs in is pinned by digest (ADR 0008).
FROM python:3.15-slim-trixie@sha256:b70a7fb3e60ceaf202ec9643be7d05cfddd334840ec58c54cda64242d743e41d AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

FROM base AS tools
COPY gen/requirements.txt /tools/requirements.txt
RUN pip install --no-cache-dir --root-user-action=ignore --require-hashes -r /tools/requirements.txt

# S4's settings: Structs with Meta constraints, standard collections, X | Y.
FROM tools AS gen
COPY --from=contract contract.json /contract/contract.json
RUN mkdir -p /gen/pyspike && datamodel-codegen --input /contract/contract.json --input-file-type jsonschema \
      --output-model-type msgspec.Struct --target-python-version 3.14 --disable-timestamp \
      --use-standard-collections --use-union-operator --output /gen/pyspike/contract.py

FROM scratch AS gen-out
COPY --from=gen /gen/ /

# Each candidate's packages, into a folder of their own, then compiled to
# bytecode here, so the read-only image never needs to write any.
FROM base AS deps-stdlib
COPY requirements-stdlib.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --root-user-action=ignore --require-hashes --target /deps -r /tmp/requirements.txt

FROM base AS deps-starlette
COPY requirements-starlette.txt requirements-stdlib.txt /tmp/
RUN pip install --no-cache-dir --root-user-action=ignore --require-hashes --target /deps -r /tmp/requirements-starlette.txt

# The service's code, with freshly generated types and the contract it
# checks against, never the committed copy.
FROM base AS app
COPY pyspike/ /app/pyspike/
COPY --from=gen /gen/pyspike/contract.py /app/pyspike/contract.py
COPY --from=contract contract.json /app/pyspike/contract.json
RUN python -m compileall -q /app/pyspike

# Shared by both candidates: a non-root user that owns nothing, and the code
# on PYTHONPATH. -P keeps the working folder off sys.path. The base image
# ships Python's standard library without bytecode, and a read-only image
# can't cache any, so every start, health checks included, compiled what it
# imported: compiled here instead (README, "Startup").
FROM base AS runtime
RUN python -m compileall -q -j 0 /usr/local/lib/python3.15 \
 && useradd --system --uid 10001 --home-dir /nonexistent --no-create-home --shell /usr/sbin/nologin pyspike
ENV PYTHONPATH=/app/deps:/app
WORKDIR /app
COPY --from=app /app/pyspike /app/pyspike
EXPOSE 8080

FROM runtime AS starlette
COPY --from=deps-starlette /deps /app/deps
USER pyspike
ENTRYPOINT ["python", "-P", "-m", "pyspike.server_starlette"]

FROM runtime AS check
COPY --from=deps-stdlib /deps /app/deps
COPY check/requirements.txt /tmp/check.txt
RUN pip install --no-cache-dir --root-user-action=ignore --require-hashes -r /tmp/check.txt
COPY check/ /app/check/
USER pyspike
ENTRYPOINT ["python", "-P"]

# The default target: candidate A.
FROM runtime AS stdlib
COPY --from=deps-stdlib /deps /app/deps
USER pyspike
ENTRYPOINT ["python", "-P", "-m", "pyspike.server_stdlib"]
