# The contract validator (ADR 0008): each contract.json against JSON Schema
# 2020-12's meta-schema, and each openapi.yaml, with its $refs, by
# openapi-spec-validator.
FROM python:3.14-slim-trixie@sha256:38252129834048ebaf378a26f982717f92dc6328708291e8638eb3d9c5940e58
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir --root-user-action=ignore --require-hashes -r requirements.txt
COPY validate.py .
USER nobody
ENTRYPOINT ["python", "/app/validate.py"]
CMD ["/contracts"]
