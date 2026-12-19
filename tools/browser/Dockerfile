# The browser test (#34): Playwright for Python, with its browsers, and pytest.
# Playwright's pip version must match the image's tag.
FROM mcr.microsoft.com/playwright/python:v1.66.1-noble@sha256:1d5f6a9023d01cfbde83df74ac04bd7993bdde2ca3533ae78d1d06db8a2bc9f2
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --break-system-packages --require-hashes -r /tmp/requirements.txt
WORKDIR /test
COPY pytest.ini test_app.py test_browser.py ./
USER pwuser
ENTRYPOINT ["python3", "-m", "pytest", "-p", "no:cacheprovider", "-q", "--tb=short", "-rf"]
