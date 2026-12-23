# Candidate 2: tools/browser's image on a plain Python base, with the browser
# installed by the pinned pip package itself, so only requirements.txt names
# Playwright's version. Built with tools/browser as its context:
#   docker build -f spikes/playwright-pairing/plain-python.Dockerfile tools/browser
# Python 3.12, as requirements.txt is compiled for (and as the Playwright image has).
FROM python:3.12-slim-trixie@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
COPY requirements.txt /tmp/requirements.txt
# libatomic1 first: on arm64, the package's bundled Node, which runs
# `playwright install`, needs it, and the slim image lacks it (the first try
# failed there). curl, and a pwuser, because test.sh runs curl in this image
# and chowns the state volume to pwuser, as the Playwright image provides.
# --with-deps runs apt-get as root: Chromium's shared libraries and fonts.
# --only-shell: the headless shell alone, which chromium.launch() runs headless.
RUN apt-get update \
 && apt-get install -y --no-install-recommends libatomic1 curl \
 && pip install --no-cache-dir --require-hashes -r /tmp/requirements.txt \
 && playwright install --with-deps --only-shell chromium \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --create-home pwuser
WORKDIR /test
COPY pytest.ini test_app.py test_browser.py ./
USER pwuser
ENTRYPOINT ["python3", "-m", "pytest", "-p", "no:cacheprovider", "-q", "--tb=short", "-rf"]
