FROM python:3.14-slim-trixie
RUN pip install --no-cache-dir oracledb==26.2.0
WORKDIR /app
COPY migrate.py run-all.sh ./
ENTRYPOINT ["sh", "/app/run-all.sh"]
