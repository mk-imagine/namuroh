# The browser test (#34): Playwright for Python, with Chromium, and pytest, on
# a plain Python base. Playwright has one version, the pip package's in
# requirements.txt: `playwright install` fetches the browser build that
# release names, so a PR that moves the package moves the browser (ADR 0016).
FROM python:3.15-slim-trixie@sha256:b70a7fb3e60ceaf202ec9643be7d05cfddd334840ec58c54cda64242d743e41d
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
COPY requirements.txt /tmp/requirements.txt
# libatomic1 first: the package's bundled Node.js, which runs `playwright
# install`, needs it on Linux. curl and pwuser: test.sh runs curl in this
# image and gives the state volume to pwuser. --with-deps installs Chromium's
# libraries and fonts with apt-get; --only-shell installs the headless shell
# alone, which chromium.launch() runs.
RUN apt-get update \
 && apt-get install -y --no-install-recommends libatomic1 curl \
 && pip install --no-cache-dir --root-user-action=ignore --require-hashes -r /tmp/requirements.txt \
 && playwright install --with-deps --only-shell chromium \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --create-home pwuser
WORKDIR /test
COPY pytest.ini test_app.py test_lottery.py test_lottery_start.py test_lottery_cards.py test_browser.py ./
USER pwuser
ENTRYPOINT ["python3", "-m", "pytest", "-p", "no:cacheprovider", "-q", "--tb=short", "-rf"]
