# The lottery calculator (Phase 2, Stage 4), Python's first service. Build
# context: this folder, with contracts/lottery as the named context
# "contract" (ADR 0012). Stages (ADR 0008, "Python as a server"):
#   tools, gen, gen-out  the contract's types, msgspec Structs from
#                        datamodel-code-generator 0.111.0; the contracts check
#                        (tools/contracts/check.sh) compares them with the
#                        committed lottery/contract.py
#   deps       the runtime's packages, from the lock's hashes
#   app        both packages, namuroh/ (the helper) and lottery/ (the
#              service), with freshly generated types, the contract the
#              service checks against, never the committed copy, and the
#              schema of what it reads from its source (feed.schema.json)
#   test-deps  the test tools, over the packages and the code
#   test       mypy --strict and the unit tests: CI's and the README's target
#   test-db    the database tests (test-db/), run by test-db.sh
#   runtime    the last (default) stage: the service, non-root, with no pip
# Only the gen, deps and app stages' files go into the service: tests/ and
# test-db/ are the test stages' alone, so changing them changes no release
# image.
FROM python:3.15-slim-trixie@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

FROM base AS tools
COPY gen/requirements.txt /tools/requirements.txt
RUN pip install --no-cache-dir --root-user-action=ignore --require-hashes -r /tools/requirements.txt

FROM tools AS gen
COPY --from=contract contract.json /contract/contract.json
RUN mkdir -p /gen/lottery && datamodel-codegen --input /contract/contract.json --input-file-type jsonschema \
      --output-model-type msgspec.Struct --target-python-version 3.14 --disable-timestamp \
      --use-standard-collections --use-union-operator --set-default-enum-member --output /gen/lottery/contract.py

FROM scratch AS gen-out
COPY --from=gen /gen/ /

# The packages, in a folder of their own, never the base image's
# site-packages, compiled to bytecode as they're installed: the service runs
# read-only, so it can't cache any itself.
FROM base AS deps
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --root-user-action=ignore --require-hashes --target /app/deps -r /tmp/requirements.txt

FROM base AS app
COPY namuroh/ /app/namuroh/
COPY lottery/ /app/lottery/
COPY --from=gen /gen/lottery/contract.py /app/lottery/contract.py
COPY --from=contract contract.json /app/lottery/contract.json
COPY feed.schema.json /app/lottery/feed.schema.json
RUN python -m compileall -q /app/namuroh /app/lottery

FROM base AS test-deps
COPY requirements-dev.txt /tmp/requirements-dev.txt
RUN pip install --no-cache-dir --root-user-action=ignore --require-hashes -r /tmp/requirements-dev.txt
ENV PYTHONPATH=/app/deps:/app
WORKDIR /app
COPY --from=deps /app/deps /app/deps
COPY --from=app /app/namuroh /app/namuroh
COPY --from=app /app/lottery /app/lottery

FROM test-deps AS test
COPY tests/ tests/
# Starlette's request.url is never read (ADR 0008): two advisories poison it,
# and the service needs only the query string and the router's parameters.
RUN if grep -rnE 'request\.(url|base_url)\b' namuroh lottery --include='*.py'; then echo "request.url is read"; exit 1; fi \
 && mypy --strict --cache-dir=/dev/null namuroh lottery tests \
 && python -P -m pytest -p no:cacheprovider -q --tb=short tests

# They share the unit tests' figures and helpers.
FROM test-deps AS test-db
ENV PYTHONPATH=/app/deps:/app:/app/tests
COPY tests/ tests/
COPY test-db/ test-db/
RUN mypy --strict --cache-dir=/dev/null namuroh lottery tests test-db
ENTRYPOINT ["python", "-P", "-m", "pytest", "-p", "no:cacheprovider", "-q", "--tb=short", "-rA", "test-db"]

# The base image ships the standard library with no bytecode, so every start,
# and every health check, would compile each module it imports; compiled here,
# a start takes half as long and a check a third (ADR 0008). pip goes first:
# a running service installs nothing. -P keeps the working folder off
# sys.path. It listens on 8080, and on 127.0.0.1:8081 for its own probe:
# `python -P -m namuroh.healthcheck` is its container health check. It writes
# no file, so it runs read-only with no tmpfs.
FROM base AS runtime
RUN python -m pip uninstall -y --root-user-action=ignore pip \
 && python -m compileall -q -j 0 /usr/local/lib/python3.15 \
 && useradd --system --uid 10001 --home-dir /nonexistent --no-create-home --shell /usr/sbin/nologin lottery
ENV PYTHONPATH=/app/deps:/app
WORKDIR /app
COPY --from=deps /app/deps /app/deps
COPY --from=app /app/namuroh /app/namuroh
COPY --from=app /app/lottery /app/lottery
USER lottery
EXPOSE 8080
ENTRYPOINT ["python", "-P", "-m", "lottery"]
