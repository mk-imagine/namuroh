# The conformance suite (#37): a stand-in issuer (`issuer.py serve`) and the
# tests every service runs, black box, over HTTP.
FROM python:3.15-slim-trixie@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN useradd --system --uid 10001 --home-dir /nonexistent --no-create-home --shell /usr/sbin/nologin suite \
 && mkdir /keys && chown suite /keys
WORKDIR /suite
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --root-user-action=ignore --require-hashes -r /tmp/requirements.txt
COPY suite/ /suite/
USER suite
ENTRYPOINT ["python", "/suite/run_suite.py"]
