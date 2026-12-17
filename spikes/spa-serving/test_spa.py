"""The spike's browser check (#194), run by run.sh in tools/browser's image,
inside the stack's network. Environment: SITE (https://namuroh.test),
KEYCLOAK (https://auth.namuroh.test), KC_LOCAL_TEST_PASSWORD."""

import os
import re

import pytest
from playwright.sync_api import Browser, Page, sync_playwright

SITE = os.environ["SITE"]
KEYCLOAK = os.environ["KEYCLOAK"]
PASSWORD = os.environ["KC_LOCAL_TEST_PASSWORD"]
UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")

# Records, from the first byte of the document, every #hello heading the DOM
# loses. Hydration keeps the pre-rendered nodes; a fresh render replaces them.
WATCH_HELLO = """
window.__helloRemoved = 0;
new MutationObserver((records) => {
  for (const r of records) for (const n of r.removedNodes)
    if (n.nodeType === 1 && (n.id === "hello" || n.querySelector?.("#hello"))) window.__helloRemoved++;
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


def sign_in_at_keycloak(page: Page, username: str) -> None:
    assert page.url.startswith(f"{KEYCLOAK}/realms/namuroh/"), f"not at Keycloak's form: {page.url}"
    page.fill("#username", username)
    page.fill("#password", PASSWORD)
    page.click("#kc-login")


def test_prerendered_without_javascript(browser: Browser):
    """A direct visit returns the page's own HTML: what a link-preview bot or
    a search engine reads, with no script run."""
    ctx = browser.new_context(ignore_https_errors=True, java_script_enabled=False)
    page = ctx.new_page()
    r = page.goto(f"{SITE}/hello")
    assert r.status == 200, r.status
    assert page.title() == "Hello · namuroh"
    assert page.inner_text("#hello") == "Hello, pre-rendered"
    assert page.get_attribute('meta[name="description"]', "content") == "A page pre-rendered at build time."
    ctx.close()


def test_app_takes_over_by_hydrating(browser: Browser):
    """With scripts on, the app hydrates the pre-rendered HTML in place: the
    heading is never replaced, and the button, inert in the HTML, works."""
    ctx = browser.new_context(ignore_https_errors=True)
    ctx.add_init_script(WATCH_HELLO)
    page = ctx.new_page()
    errors = watch_errors(page)
    page.goto(f"{SITE}/hello")
    page.click("#count")
    page.wait_for_selector("#count:text('clicked 1')")
    assert page.evaluate("window.__helloRemoved") == 0, "the pre-rendered heading was replaced"
    assert errors == [], errors
    ctx.close()


def test_headers(browser: Browser):
    """HTML is checked each visit; hashed assets are cached for a year; the
    app's CSP holds, with no inline script."""
    ctx = browser.new_context(ignore_https_errors=True)
    page = ctx.new_page()
    assets = []
    page.on("response", lambda r: assets.append(r) if "/assets/" in r.url else None)
    r = page.goto(f"{SITE}/hello")
    assert r.headers["cache-control"] == "no-cache", r.headers
    assert "default-src 'self'" in r.headers["content-security-policy"], r.headers
    assert r.headers["strict-transport-security"].startswith("max-age="), r.headers
    page.wait_for_load_state("networkidle")
    assert assets, "no asset loaded"
    for a in assets:
        assert a.status == 200 and a.headers["cache-control"] == "public, max-age=31536000, immutable", (a.url, a.headers)
    ctx.close()


def test_unknown_address_is_a_real_404(browser: Browser):
    """An address the app has no file for answers 404, with the app's own
    not-found page, which the app then hydrates like any other."""
    ctx = browser.new_context(ignore_https_errors=True)
    page = ctx.new_page()
    errors = watch_errors(page)
    r = page.goto(f"{SITE}/no-such-page")
    assert r.status == 404, r.status
    assert r.headers["content-type"].startswith("text/html"), r.headers
    assert page.inner_text("#not-found") == "Not found"
    assert page.title() == "Not found · namuroh"
    # The shell and the 404 page aren't addresses of their own.
    for path in ("/404.html", "/_shell.html"):
        assert ctx.request.get(f"{SITE}{path}").status == 404, path
    assert [e for e in errors if "404" not in e] == [], errors
    ctx.close()


def test_admin_area_is_the_shell(browser: Browser):
    """Every address under /admin/ returns the shell with 200, and the app
    renders the route in the browser."""
    ctx = browser.new_context(ignore_https_errors=True)
    page = ctx.new_page()
    r = page.goto(f"{SITE}/admin/users/42")
    assert r.status == 200, r.status
    assert "Admin" not in r.text(), "the shell should hold no rendered route"
    assert page.inner_text("#admin") == "Admin: /admin/users/42"
    ctx.close()


def test_signed_out_then_sign_in_then_whoami(browser: Browser):
    """Signed out, /me says so and links to the gateway's sign-in, which
    returns to /me; the app's call to whoami through the gateway then carries
    the session cookie, same origin, with no token in the browser."""
    ctx = browser.new_context(ignore_https_errors=True)
    page = ctx.new_page()
    errors = watch_errors(page)
    r = page.goto(f"{SITE}/me")
    assert r.status == 200 and page.title() == "Me · namuroh"
    page.wait_for_selector("#me-signed-out")
    # A full page load to the gateway, not a route inside the app.
    page.click("#me-signed-out a")
    sign_in_at_keycloak(page, "alice")
    page.wait_for_url(f"{SITE}/me")
    uid = page.inner_text("#uid")
    assert UUID.match(uid), uid
    assert page.inner_text("#groups") == "whoami"
    session = {c["name"]: c for c in ctx.cookies(SITE)}["__Host-namuroh_session"]
    assert session["httpOnly"] and session["secure"] and session["sameSite"] == "Lax", session
    assert not any("token" in c["name"].lower() for c in ctx.cookies()), "a token reached the browser"
    # The signed-out call's redirect, held back by the app, logged nothing.
    assert errors == [], errors

    # A direct visit to a pre-rendered page, then a move inside the app: no
    # new document from the server, only the call to whoami.
    page.goto(f"{SITE}/hello")
    page.wait_for_selector("#count")
    requests = []
    page.on("request", lambda q: requests.append((q.resource_type, q.url)))
    page.click("#to-me")
    page.wait_for_url(f"{SITE}/me")
    assert page.inner_text("#uid") == uid
    assert [u for t, u in requests if t == "document"] == [], requests
    assert (("fetch", f"{SITE}/api/whoami/me")) in requests, requests
    ctx.close()


def test_refused_by_the_service(browser: Browser):
    """carol signs in but is in no group: whoami refuses her, and the app
    shows it. The service decides, not the app."""
    ctx = browser.new_context(ignore_https_errors=True)
    page = ctx.new_page()
    page.goto(f"{SITE}/login?return_to=%2Fme")
    sign_in_at_keycloak(page, "carol")
    page.wait_for_url(f"{SITE}/me")
    page.wait_for_selector("#me-refused")
    ctx.close()
