"""The app's checks, signed out (ADR 0018): pre-rendered files, hydration,
headers, real 404s, the admin shell, and the split between the app and the
gateway at Caddy. Run by test.sh with test_browser.py's first part; its
sign-ins are there. Environment: as test_browser.py's.
"""

import os
import re

import pytest
from playwright.sync_api import Browser, Page, sync_playwright

pytestmark = pytest.mark.before_restart

SITE = os.environ["SITE"]

# Records, from the document's first byte, every #home heading the DOM loses.
# Hydration keeps the pre-rendered nodes; a fresh render replaces them.
WATCH_HOME = """
window.__homeRemoved = 0;
new MutationObserver((records) => {
  for (const r of records) for (const n of r.removedNodes)
    if (n.nodeType === 1 && (n.id === "home" || n.querySelector?.("#home"))) window.__homeRemoved++;
}).observe(document, { childList: true, subtree: true });
"""


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


def watch_errors(page: Page) -> list[str]:
    """Console errors, CSP violations among them, and uncaught exceptions."""
    errors: list[str] = []
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.on("pageerror", lambda e: errors.append(str(e)))
    return errors


def unexpected(errors: list[str], *statuses: int) -> list[str]:
    """Errors other than Chromium's own line for a response with one of these
    statuses, such as the signed-out 401 from /api/session."""
    expected = [f"the server responded with a status of {s} " for s in statuses]
    return [e for e in errors if not any(x in e for x in expected)]


def test_prerendered_without_javascript(browser: Browser):
    """A direct visit returns the route's own HTML: what a link-preview bot or
    a search engine reads, with no script run."""
    ctx = browser.new_context(ignore_https_errors=True, java_script_enabled=False)
    page = ctx.new_page()
    r = page.goto(f"{SITE}/")
    assert r.status == 200, r.status
    assert page.title() == "Home · namuroh"
    assert page.inner_text("#home") == "namuroh"
    assert page.get_attribute('meta[name="description"]', "content"), "no description"
    r = page.goto(f"{SITE}/me")
    assert r.status == 200, r.status
    assert page.title() == "Me · namuroh"
    # whoami's answer comes in the browser; the file holds the loading state.
    assert page.locator("#me-loading").count() == 1
    ctx.close()


def test_app_takes_over_by_hydrating(browser: Browser):
    """With scripts on, the app hydrates the pre-rendered HTML in place: the
    heading is never replaced, and the app, now running, asks the gateway who
    is signed in and offers a sign-in link back to this page."""
    ctx = browser.new_context(ignore_https_errors=True)
    ctx.add_init_script(WATCH_HOME)
    page = ctx.new_page()
    errors = watch_errors(page)
    page.goto(f"{SITE}/")
    page.wait_for_selector("#sign-in")
    assert page.get_attribute("#sign-in", "href") == "/login?return_to=%2F"
    assert page.evaluate("window.__homeRemoved") == 0, "the pre-rendered heading was replaced"
    assert unexpected(errors, 401) == [], errors
    ctx.close()


def test_headers(browser: Browser):
    """HTML is checked each visit; hashed assets are cached a year; the app's
    CSP holds, with no inline script; HSTS from the front door."""
    ctx = browser.new_context(ignore_https_errors=True)
    page = ctx.new_page()
    assets = []
    page.on("response", lambda r: assets.append(r) if "/assets/" in r.url else None)
    r = page.goto(f"{SITE}/")
    assert r.headers["cache-control"] == "no-cache", r.headers
    assert "default-src 'self'" in r.headers["content-security-policy"], r.headers
    assert r.headers["x-content-type-options"] == "nosniff", r.headers
    assert r.headers["strict-transport-security"].startswith("max-age="), r.headers
    assert "server" not in r.headers, r.headers
    page.wait_for_load_state("networkidle")
    assert assets, "no asset loaded"
    for a in assets:
        assert a.status == 200 and a.headers["cache-control"] == "public, max-age=31536000, immutable", (a.url, a.headers)
    ctx.close()


def test_unknown_address_is_a_real_404(browser: Browser):
    """An address the app has no file for answers 404, with the app's own
    not-found page, which the app then hydrates like any other. The
    gateway's old paths, such as /whoami/me, are now the app's, so 404."""
    ctx = browser.new_context(ignore_https_errors=True)
    page = ctx.new_page()
    errors = watch_errors(page)
    for path in ("/no-such-page", "/whoami/me"):
        r = page.goto(f"{SITE}{path}")
        assert r.status == 404, (path, r.status)
        assert r.headers["content-type"].startswith("text/html"), r.headers
        assert page.inner_text("#not-found") == "Not found"
        assert page.title() == "Not found · namuroh"
        page.wait_for_selector("#sign-in")
    # The shell and the 404 page aren't addresses of their own.
    for path in ("/404.html", "/_shell.html"):
        assert ctx.request.get(f"{SITE}{path}").status == 404, path
    assert unexpected(errors, 401, 404) == [], errors
    ctx.close()


def test_admin_area_is_the_shell(browser: Browser):
    """Every address under /admin/ returns the bare shell with 200, not to be
    indexed; the app renders it, and signed out, offers a sign-in back to it."""
    ctx = browser.new_context(ignore_https_errors=True)
    page = ctx.new_page()
    r = page.goto(f"{SITE}/admin/users/42")
    assert r.status == 200, r.status
    html = r.text()
    assert 'id="admin' not in html, "the shell should hold no rendered route"
    assert '<meta name="robots" content="noindex" />' in html
    page.wait_for_selector("#admin-signed-out")
    assert page.get_attribute("#admin-signed-out a", "href") == "/login?return_to=%2Fadmin%2Fusers%2F42"
    assert page.title() == "Admin · namuroh"
    ctx.close()


def test_api_signed_out_is_401(browser: Browser):
    """Signed out, the gateway answers 401 under /api/ with the error shape,
    never a redirect, for every method; so the app's fetch sees a status."""
    ctx = browser.new_context(ignore_https_errors=True)
    not_signed_in = {"error": "not signed in"}
    for path in ("/api/whoami/me", "/api/session"):
        r = ctx.request.get(f"{SITE}{path}", max_redirects=0)
        assert r.status == 401 and "location" not in r.headers, (path, r.status, r.headers)
        assert r.headers["content-type"] == "application/json" and r.json() == not_signed_in, (path, r.text())
    r = ctx.request.post(f"{SITE}/api/whoami/notes", data='{"text":"x"}', max_redirects=0,
                         headers={"Content-Type": "application/json", "Origin": SITE})
    assert r.status == 401 and r.json() == not_signed_in, (r.status, r.text())
    # The gateway's own 404s, in the same shape.
    for path, want in (("/api/nope/x", {"error": "no such service"}), ("/api/", {"error": "not found"})):
        r = ctx.request.get(f"{SITE}{path}", max_redirects=0)
        assert r.status == 404 and r.json() == want, (path, r.status, r.text())

    page = ctx.new_page()
    page.goto(f"{SITE}/")
    seen = page.evaluate("""async () => {
        const r = await fetch("/api/whoami/me");
        return { status: r.status, type: r.type, url: r.url };
    }""")
    assert seen == {"status": 401, "type": "basic", "url": f"{SITE}/api/whoami/me"}, seen
    ctx.close()


def test_gateway_paths_reach_the_gateway(browser: Browser):
    """Caddy sends the gateway's paths to the gateway, and the rest to the app."""
    ctx = browser.new_context(ignore_https_errors=True)
    r = ctx.request.get(f"{SITE}/healthz")
    assert r.status == 200 and r.text() == "ok", (r.status, r.text())
    # Sign-out is a POST: the gateway refuses a GET, where the app would
    # answer 404. (Not /login: test_browser.py's sign-ins need the sign-in
    # limit's 20 a minute.)
    r = ctx.request.get(f"{SITE}/logout", max_redirects=0)
    assert r.status == 405, (r.status, r.headers)
    r = ctx.request.get(f"{SITE}/me")
    assert r.status == 200 and r.headers["content-type"].startswith("text/html"), r.headers
    assert re.search(r"/assets/index-[\w-]+\.js", r.text()), "not the app's file"
    ctx.close()
