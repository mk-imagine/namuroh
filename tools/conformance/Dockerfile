# The conformance suite (#37): a stand-in issuer (`issuer.py serve`) and the
# tests every service runs, black box, over HTTP.
FROM python:3.14-slim-trixie@sha256:38252129834048ebaf378a26f982717f92dc6328708291e8638eb3d9c5940e58
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN useradd --system --uid 10001 --home-dir /nonexistent --no-create-home --shell /usr/sbin/nologin suite \
 && mkdir /keys && chown suite /keys
WORKDIR /suite
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --root-user-action=ignore --require-hashes -r /tmp/requirements.txt
COPY suite/ /suite/
USER suite
ENTRYPOINT ["python", "/suite/run_suite.py"]
