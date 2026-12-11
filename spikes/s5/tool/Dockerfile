FROM python:3.14-slim-trixie
RUN pip install --no-cache-dir --root-user-action=ignore oracledb==26.2.0
WORKDIR /app
COPY s5.py ./
ENTRYPOINT ["python", "/app/s5.py"]
