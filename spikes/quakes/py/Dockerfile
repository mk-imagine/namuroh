# The spike's Python helpers: the throwaway schema (setup.py), the stand-in
# feed (stub.py) and the session counts under load (measure.py).
# python-oracledb 26.2.0, thin, on the migration runner's base image.
FROM python:3.15-slim-trixie@sha256:b70a7fb3e60ceaf202ec9643be7d05cfddd334840ec58c54cda64242d743e41d
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir --root-user-action=ignore --require-hashes -r requirements.txt
COPY *.py ./
USER nobody
ENTRYPOINT ["python", "-I"]
