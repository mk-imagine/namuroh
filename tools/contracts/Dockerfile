# The contract validator (ADR 0008): each contract.json against JSON Schema
# 2020-12's meta-schema, and each openapi.yaml, with its $refs, by
# openapi-spec-validator.
FROM python:3.15-slim-trixie@sha256:b70a7fb3e60ceaf202ec9643be7d05cfddd334840ec58c54cda64242d743e41d
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir --root-user-action=ignore --require-hashes -r requirements.txt
COPY validate.py .
USER nobody
ENTRYPOINT ["python", "/app/validate.py"]
CMD ["/contracts"]
