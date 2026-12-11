FROM python:3.14-slim-trixie
RUN pip install --no-cache-dir oracledb==26.2.0
WORKDIR /app
COPY drcp.py .
ENTRYPOINT ["python", "/app/drcp.py"]
