# The browser test (#34): Playwright for Python, with its browsers, and pytest.
# Playwright's pip version must match the image's tag.
FROM mcr.microsoft.com/playwright/python:v1.66.0-noble@sha256:3bf4f79ee1a783259b966e0b6f5ec2275c50090afdcb08b12bb4cc03d53396d0
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --break-system-packages --require-hashes -r /tmp/requirements.txt
WORKDIR /test
COPY pytest.ini test_app.py test_browser.py ./
USER pwuser
ENTRYPOINT ["python3", "-m", "pytest", "-p", "no:cacheprovider", "-q", "--tb=short", "-rf"]
