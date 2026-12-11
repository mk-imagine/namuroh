# S3 hello service in Python (B). The test runner reuses this image for
# PyJWT and cryptography. Throwaway.
FROM python:3.14-slim-trixie
RUN pip install --no-cache-dir pyjwt==2.15.1 cryptography==51.0.1
COPY app.py /app/app.py
USER nobody
EXPOSE 8000
ENTRYPOINT ["python", "/app/app.py"]
