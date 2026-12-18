# tools/conformance's suite, as its own Dockerfile builds it, with the spike's
# two additions (named context "suite": tools/conformance):
#   quakes_numbers.py  `type: number` in bodies (the suite builds only
#                      strings, integers, booleans and arrays today)
#   test_query.py      query parameters (the suite checks none today)
# Both belong in tools/conformance with Stage 3's first slice.
FROM python:3.15-slim-trixie@sha256:b70a7fb3e60ceaf202ec9643be7d05cfddd334840ec58c54cda64242d743e41d
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN useradd --system --uid 10001 --home-dir /nonexistent --no-create-home --shell /usr/sbin/nologin suite \
 && mkdir /keys && chown suite /keys
WORKDIR /suite
COPY --from=suite requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --root-user-action=ignore --require-hashes -r /tmp/requirements.txt
COPY --from=suite suite/ /suite/
COPY quakes_numbers.py test_query.py /suite/
USER suite
ENTRYPOINT ["python", "/suite/run_suite.py", "-p", "quakes_numbers"]
