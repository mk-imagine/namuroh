# The migration runner (ADR 0003), and a test stage with git and pytest.
FROM python:3.14-slim-trixie@sha256:38252129834048ebaf378a26f982717f92dc6328708291e8638eb3d9c5940e58 AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN useradd --system --uid 10001 --home-dir /nonexistent --no-create-home --shell /usr/sbin/nologin migrate
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir --root-user-action=ignore --require-hashes -r requirements.txt
COPY rules.py migrate.py session_budget.py ./
USER migrate
ENTRYPOINT ["python", "/app/migrate.py"]
CMD ["apply", "/migrations"]

FROM runtime AS test
USER root
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*
COPY requirements-dev.txt .
RUN pip install --no-cache-dir --root-user-action=ignore --require-hashes -r requirements-dev.txt
COPY check_changes.py ./
COPY tests ./tests
USER migrate
ENV HOME=/tmp
ENTRYPOINT ["python", "-m", "pytest", "-p", "no:cacheprovider"]
CMD ["-q", "--tb=short", "tests"]

# The default target: the runner alone.
FROM runtime
