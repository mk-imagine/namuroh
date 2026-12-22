"""The browser test (#34): a real browser signs in from the app through the
gateway, uses whoami, the pages service and the admin area, and signs out
(ADR 0018); and pages are pre-rendered as they're published (ADR 0019).
Run by test.sh in three parts: `-m before_restart`; `-m renderer_down`, with
the renderer stopped; then `-m after_restart`, after the renderer is started
again and the gateway and Redis are restarted. test_app.py holds the app's
signed-out checks.

Environment: SITE (https://namuroh.test), KEYCLOAK (https://auth.namuroh.test),
both through Caddy, whose certificates come from its own local CA (the
browser accepts them: ignore_https_errors); KEYCLOAK_DIRECT
(http://keycloak:8080), inside the network, for the admin API, which Caddy
doesn't pass (#141);
KC_LOCAL_TEST_PASSWORD, KC_BOOTSTRAP_ADMIN_PASSWORD, STATE_DIR (shared
between the two parts), TOKEN_LIFESPAN (the gateway's access tokens, seconds).
"""

import json
import os
import re
import time
from pathlib import Path
from urllib.parse import quote

import pytest
from playwright.sync_api import Browser, BrowserContext, Page, expect, sync_playwright
from test_app import BROWSER_ENCODINGS, raw

SITE = os.environ["SITE"]
KEYCLOAK = os.environ["KEYCLOAK"]
KEYCLOAK_DIRECT = os.environ["KEYCLOAK_DIRECT"]
PASSWORD = os.environ["KC_LOCAL_TEST_PASSWORD"]
STATE = Path(os.environ["STATE_DIR"])
ALICE = STATE / "alice.json"
# bob's sign-in, from test_admin_area, for the later parts.
BOB = STATE / "bob.json"
UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


def sign_in(page: Page, username: str, path: str = "/me") -> None:
    """Signs in through the gateway, as the app's sign-in links do: /login,
    Keycloak's form, then back to the path."""
    page.goto(f"{SITE}/login?return_to={quote(path, safe='')}")
    at_keycloak(page, username)
    page.wait_for_url(f"{SITE}{path}")


def at_keycloak(page: Page, username: str) -> None:
    """Fills in Keycloak's form."""
    assert page.url.startswith(f"{KEYCLOAK}/realms/namuroh/"), f"not at Keycloak's form: {page.url}"
    page.fill("#username", username)
    page.fill("#password", PASSWORD)
    page.click("#kc-login")


def body_json(page: Page):
    return json.loads(page.inner_text("body"))


def fetch(page: Page, path: str, method: str = "GET", body=None, headers: dict | None = None) -> dict:
    """fetch() from the page, as the app does: same origin, with the cookie.
    Redirects aren't followed, so one would show as an opaque redirect."""
    return page.evaluate(
        """async ([url, method, body, headers]) => {
            const opts = { method, redirect: "manual", headers };
            if (body !== null) { opts.body = typeof body === "string" ? body : JSON.stringify(body);
                                 opts.headers["Content-Type"] = "application/json"; }
            const r = await fetch(url, opts);
            const text = r.type === "opaqueredirect" ? "" : await r.text();
            return { status: r.status, type: r.type, contentType: r.headers.get("content-type"),
                     etag: r.headers.get("etag"), text };
        }""",
        [f"{SITE}{path}", method, body, headers or {}],
    )


def at_keycloak_form(page: Page) -> bool:
    return page.url.startswith(f"{KEYCLOAK}/realms/namuroh/") and page.locator("#password").count() == 1


# --- Before the restart --------------------------------------------------------


@pytest.mark.before_restart
def test_https_only(browser: Browser):
    """Caddy (#35): plain HTTP and www redirect to the HTTPS name, and every
    answer carries HSTS."""
    ctx = browser.new_context(ignore_https_errors=True)
    host = SITE.removeprefix("https://")
    for start in (f"http://{host}/me", f"https://www.{host}/me"):
        r = ctx.request.get(start, max_redirects=0)
        assert r.status in (301, 308), (start, r.status)
        assert r.headers["location"] == f"{SITE}/me", (start, r.headers["location"])
    r = ctx.request.get(f"{SITE}/healthz", max_redirects=0)
    assert r.headers.get("strict-transport-security", "").startswith("max-age="), r.headers
    r = ctx.request.get(f"{KEYCLOAK}/realms/namuroh/.well-known/openid-configuration")
    assert r.ok and r.json()["issuer"] == f"{KEYCLOAK}/realms/namuroh", r.text()
    assert r.headers.get("strict-transport-security", "").startswith("max-age="), r.headers
    ctx.close()


@pytest.mark.before_restart
def test_sign_in_and_read(browser: Browser):
    """Signed out, /me sends the visitor home with a notice, whose sign-in
    returns to /me through Keycloak (decided 2026-12-17); the app's call to
    whoami through the gateway then carries the session cookie, same origin,
    with no token in the browser."""
    ctx = browser.new_context(ignore_https_errors=True)
    page = ctx.new_page()
    page.goto(f"{SITE}/me")
    page.wait_for_url(f"{SITE}/")
    page.wait_for_selector("#signed-out-notice")
    assert page.get_attribute("#notice-sign-in", "href") == "/login?return_to=%2Fme"
    page.click("#notice-sign-in")  # a full page load to the gateway
    at_keycloak(page, "alice")
    page.wait_for_url(f"{SITE}/me")
    page.wait_for_selector("#uid")
    me = json.loads(fetch(page, "/api/whoami/me")["text"])
    assert UUID.match(me["namuroh_uid"]), me
    assert me["groups"] == ["whoami"], me
    assert page.inner_text("#uid") == me["namuroh_uid"]
    assert page.inner_text("#groups") == "whoami"
    # The nav: a sign-out, and no admin area for alice.
    page.wait_for_selector("#sign-out")
    assert page.locator("#nav-admin").count() == 0
    cookies = {c["name"]: c for c in ctx.cookies(SITE)}
    # Over HTTPS: the __Host- prefix and Secure (#35).
    session = cookies["__Host-namuroh_session"]
    assert session["httpOnly"] and session["secure"] and session["sameSite"] == "Lax", session
    assert session["path"] == "/" and not session["domain"].startswith("."), session
    assert not any("token" in c["name"].lower() for c in ctx.cookies()), "a token reached the browser"
    STATE.mkdir(parents=True, exist_ok=True)
    (STATE / "alice-uid").write_text(me["namuroh_uid"])
    ctx.storage_state(path=ALICE)

    # A direct visit to a pre-rendered page, then a move inside the app: no
    # new document from the server, only the call to whoami.
    page.goto(f"{SITE}/")
    page.wait_for_selector("#sign-out")
    requests = []
    page.on("request", lambda q: requests.append((q.resource_type, q.url)))
    page.click("#nav-me")
    page.wait_for_url(f"{SITE}/me")
    page.wait_for_selector("#uid")
    assert page.inner_text("#uid") == me["namuroh_uid"]
    assert [u for t, u in requests if t == "document"] == [], requests
    assert ("fetch", f"{SITE}/api/whoami/me") in requests, requests
    ctx.close()


@pytest.mark.before_restart
def test_session(browser: Browser):
    """/api/session names the signed-in user and groups, from the gateway's
    own token, uncached."""
    ctx = browser.new_context(ignore_https_errors=True, storage_state=ALICE)
    r = ctx.request.get(f"{SITE}/api/session", max_redirects=0)
    assert r.status == 200 and r.headers["cache-control"] == "no-store", (r.status, r.headers)
    assert r.json() == {"namuroh_uid": (STATE / "alice-uid").read_text(), "groups": ["whoami"]}, r.text()
    ctx.close()


@pytest.mark.before_restart
def test_signed_in_answers_not_compressed(browser: Browser):
    """#259, BREACH: an answer that depends on the session is never
    compressed, whatever the browser accepts, the gateway's own or a
    service's: its size could leak what it holds. A note long enough that
    the notes' list is past any compressor's smallest size. A public read
    still is compressed, signed in: it goes with no session."""
    ctx = browser.new_context(ignore_https_errors=True, storage_state=ALICE)
    r = ctx.request.post(f"{SITE}/api/whoami/notes", data=json.dumps({"text": "a long note " * 80}),
                         headers={"Content-Type": "application/json", "Origin": SITE})
    assert r.status == 201, (r.status, r.text())
    ctx.close()
    cookie = next(c for c in json.loads(ALICE.read_text())["cookies"] if c["name"] == "__Host-namuroh_session")
    session = f"{cookie['name']}={cookie['value']}"
    code, _, notes = raw(f"{SITE}/api/whoami/notes", cookie=session)
    assert code == 200 and len(notes) > 1000, (code, len(notes))
    for path in ("/api/session", "/api/whoami/me", "/api/whoami/notes"):
        code, headers, _ = raw(f"{SITE}{path}", BROWSER_ENCODINGS, cookie=session)
        assert code == 200 and "content-encoding" not in headers, (path, code, headers)
    code, headers, _ = raw(f"{SITE}/api/quakes/recent?limit=50", BROWSER_ENCODINGS, cookie=session)
    assert code == 200 and headers.get("content-encoding") == "br", (code, headers)


@pytest.mark.before_restart
def test_admin_area(browser: Browser):
    """The admin area shows to the admin group alone: bob, in it, sees it
    and its link, and edits pages there (Stage 2's second slice); alice, in
    whoami's group only, is told she isn't in it, and the pages service
    refuses her writes itself."""
    ctx = browser.new_context(ignore_https_errors=True)
    page = ctx.new_page()
    page.goto(f"{SITE}/admin/pages")
    page.wait_for_url(f"{SITE}/")
    page.wait_for_selector("#signed-out-notice")
    page.click("#notice-sign-in")
    at_keycloak(page, "bob")
    page.wait_for_url(f"{SITE}/admin/pages")
    page.wait_for_selector("#admin #pages-list")
    ctx.storage_state(path=BOB)
    assert page.locator("#nav-admin").count() == 1
    session = json.loads(fetch(page, "/api/session")["text"])
    assert session["groups"] == ["admin"], session
    # whoami still decides for itself: bob isn't in its group.
    assert fetch(page, "/api/whoami/me")["status"] == 403
    # The pages service's admin list, through the gateway's exchanged token
    # for the pages audience: bob is in the admin group. The app lists it.
    listed = fetch(page, "/api/pages/all")
    assert listed["status"] == 200, listed
    assert {"slug": "about", "published": True} in [
        {"slug": p["slug"], "published": p["published"]} for p in json.loads(listed["text"])["pages"]], listed
    assert page.inner_text('#pages-list tr[data-slug="about"] .status') == "Published"

    edit_pages(browser, page)
    ctx.close()

    ctx = browser.new_context(ignore_https_errors=True, storage_state=ALICE)
    page = ctx.new_page()
    page.goto(f"{SITE}/admin")
    page.wait_for_selector("#admin-refused")
    assert page.locator("#admin, #nav-admin").count() == 0
    # The pages service decides for itself too: alice isn't an admin, so she
    # can't list, read a draft, write or delete, whatever she sends. Its
    # public read is still hers, signed in, with no token sent.
    assert fetch(page, "/api/pages/all")["status"] == 403
    assert fetch(page, "/api/pages/all/about")["status"] == 403
    for method, headers in (("PUT", {"If-None-Match": "*"}), ("PUT", {"If-Match": '"1"'}), ("PUT", {})):
        r = fetch(page, "/api/pages/all/alice-was-here", method, PAGE, headers)
        assert r["status"] == 403 and json.loads(r["text"]) == {"error": "not allowed"}, (headers, r)
    assert fetch(page, "/api/pages/all/about", "DELETE", None, {"If-Match": '"1"'})["status"] == 403
    assert fetch(page, "/api/pages/published/about")["status"] == 200
    assert fetch(page, "/api/pages/published/alice-was-here")["status"] == 404
    ctx.close()


PAGE = {"title": "A page", "description": "Written in a browser.", "markdown": "Some text.", "published": False}
SLUG = "browser-test"


def public(browser: Browser, slug: str) -> int:
    """GET /api/pages/published/{slug}, signed out, from a context of its own."""
    ctx = browser.new_context(ignore_https_errors=True)
    status = ctx.request.get(f"{SITE}/api/pages/published/{slug}", max_redirects=0).status
    ctx.close()
    return status


def direct(browser: Browser, slug: str) -> dict:
    """A direct visit to /{slug}, signed out, with no script run, as a
    link-preview bot makes it: the status, and what the document says."""
    ctx = browser.new_context(ignore_https_errors=True, java_script_enabled=False)
    page = ctx.new_page()
    r = page.goto(f"{SITE}/{slug}")
    seen = {"status": r.status, "title": page.title()}
    if r.status == 200:
        og = page.locator('meta[property="og:title"]')
        url = page.locator('meta[property="og:url"]')
        seen.update(og_title=og.get_attribute("content") if og.count() else None,
                    og_url=url.get_attribute("content") if url.count() else None,
                    text=page.inner_text("#page p") if page.locator("#page p").count() else None)
    ctx.close()
    return seen


def rendered(page: Page) -> str:
    """The editor's word on the last save's render."""
    return page.wait_for_selector("#render-status").get_attribute("class")


def edit_pages(browser: Browser, page: Page) -> None:
    """bob, signed in, creates a page in the admin area, with the live
    preview; publishes it, and the public read shows it; edits it again,
    while a second tab's stale save is refused; unpublishes it (404); and
    deletes it, after confirming. The API's errors show in the editor."""
    # A new page: the preview renders the Markdown as it's typed, with the
    # public page's components (title h1, headings from h2).
    page.click("#new-page")
    page.wait_for_url(f"{SITE}/admin/pages/new")
    page.fill("#page-slug", "admin")  # the right shape, but reserved
    page.fill("#page-title", "Written here")
    page.fill("#page-description", "A page written in the browser test.")
    page.fill("#page-markdown", "First words.\n\n# A section\n\nWith **bold** text.")
    assert page.inner_text("#preview-page h1") == "Written here"
    assert page.inner_text("#preview-page h2") == "A section"
    assert page.inner_text("#preview-page strong") == "bold"
    # 400 from the service, shown.
    page.click("#save")
    page.wait_for_selector("#editor-error")
    assert "refused it: not a page's address" in page.inner_text("#editor-error"), page.inner_text("#editor-error")
    page.fill("#page-slug", SLUG)
    page.click("#save")
    page.wait_for_url(f"{SITE}/admin/pages/edit/{SLUG}")
    page.wait_for_selector("#page-status")
    assert page.inner_text("#page-status") == "Draft"
    assert public(browser, SLUG) == 404, "a draft was served"
    # Rendered, a draft: its address has no file, a real 404.
    assert rendered(page) == "rendered", page.inner_text("#render-status")
    assert direct(browser, SLUG)["status"] == 404

    # Published: rendered after the save, so a direct visit gets its file,
    # 200, with its own title and Open Graph tags, before any script. "$&"
    # in the text stays as written, never a replacement pattern.
    words = "Published words: $& and $' stay."
    page.fill("#page-markdown", f"{words}\n\n# A section")
    page.click("#publish")
    page.wait_for_selector("#editor-saved")
    assert page.inner_text("#editor-saved") == "Published."
    assert page.inner_text("#page-status") == "Published"
    assert rendered(page) == "rendered", page.inner_text("#render-status")
    assert public(browser, SLUG) == 200
    assert direct(browser, SLUG) == {"status": 200, "title": "Written here · namuroh", "og_title": "Written here",
                                     "og_url": f"{SITE}/{SLUG}", "text": words}
    reader = browser.new_context(ignore_https_errors=True)
    rp = reader.new_page()
    rp.goto(f"{SITE}/{SLUG}")
    rp.wait_for_selector("#page")
    assert rp.inner_text("#page h1") == "Written here"
    assert rp.inner_text("#page p") == words
    reader.close()
    listed = fetch(page, "/api/pages/all")
    assert {"slug": SLUG, "published": True} in [
        {"slug": p["slug"], "published": p["published"]} for p in json.loads(listed["text"])["pages"]], listed

    # Two tabs: the second saves first; the first, still on the version it
    # loaded, is refused (412) and nothing is lost; it loads the change.
    other = page.context.new_page()
    other.goto(f"{SITE}/admin/pages/edit/{SLUG}")
    other.wait_for_selector("#page-title")
    other.fill("#page-title", "Changed in another tab")
    other.click("#save")
    other.wait_for_selector("#editor-saved")
    page.fill("#page-title", "Changed in the first tab")
    page.click("#save")
    page.wait_for_selector("#editor-error")
    assert "changed since it was loaded" in page.inner_text("#editor-error"), page.inner_text("#editor-error")
    r = fetch(page, f"/api/pages/all/{SLUG}")
    assert json.loads(r["text"])["title"] == "Changed in another tab", r
    # The file is the saved version: rendered after the commit, not before.
    assert direct(browser, SLUG)["title"] == "Changed in another tab · namuroh"
    page.click("#reload")
    # (expect, not wait_for_function: the app's CSP refuses eval.)
    expect(page.locator("#page-title")).to_have_value("Changed in another tab")
    other.close()

    # The service's own refusals through the gateway: no condition (428),
    # a stale version (412), a body too large (413), and one that breaks
    # the contract (400). Nothing changes.
    etag = r["etag"]
    assert etag and etag.startswith('"'), r
    assert fetch(page, f"/api/pages/all/{SLUG}", "PUT", PAGE)["status"] == 428
    assert fetch(page, f"/api/pages/all/{SLUG}", "DELETE")["status"] == 428
    assert fetch(page, f"/api/pages/all/{SLUG}", "PUT", PAGE, {"If-Match": '"0"'})["status"] == 412
    big = fetch(page, f"/api/pages/all/{SLUG}", "PUT", {**PAGE, "markdown": "a" * (3 << 20)}, {"If-Match": etag})
    assert big["status"] == 413 and "error" in json.loads(big["text"]), big
    assert fetch(page, f"/api/pages/all/{SLUG}", "PUT", {**PAGE, "title": ""}, {"If-Match": etag})["status"] == 400
    assert fetch(page, f"/api/pages/all/{SLUG}")["etag"] == etag, "a refused write changed the page"

    # Unpublished: a draft again, and the public read answers 404.
    page.click("#unpublish")
    expect(page.locator("#page-status")).to_have_text("Draft")
    assert page.inner_text("#editor-saved") == "Unpublished: it's a draft now."
    assert public(browser, SLUG) == 404
    # Its file is gone: a real 404 at its address (test.sh checks the volume).
    assert rendered(page) == "rendered", page.inner_text("#render-status")
    assert direct(browser, SLUG)["status"] == 404
    page.click("#publish")
    expect(page.locator("#page-status")).to_have_text("Published")
    assert direct(browser, SLUG)["status"] == 200

    # Deleted, after a confirmation; a cancel first deletes nothing.
    page.click("#delete")
    page.wait_for_selector("#confirm-delete")
    page.click("#confirm-delete-no")
    assert page.locator("#confirm-delete").count() == 0
    assert fetch(page, f"/api/pages/all/{SLUG}")["status"] == 200
    page.click("#delete")
    page.click("#confirm-delete-yes")
    page.wait_for_url(f"{SITE}/admin/pages")
    page.wait_for_selector("#pages-list")
    assert page.locator(f'#pages-list tr[data-slug="{SLUG}"]').count() == 0
    assert fetch(page, f"/api/pages/all/{SLUG}")["status"] == 404
    assert public(browser, SLUG) == 404
    # Deleted while published: its file is gone too.
    assert direct(browser, SLUG)["status"] == 404

    # A page to delete while the renderer is down (test_renderer_down).
    r = fetch(page, f"/api/pages/all/{GONE}", "PUT", {**PAGE, "published": True}, {"If-None-Match": "*"})
    assert r["status"] == 201 and json.loads(r["text"])["rendered"] is True, r
    assert direct(browser, GONE)["status"] == 200


GONE = "deleted-while-down"
DOWN = "published-while-down"


@pytest.mark.renderer_down
def test_renderer_down(browser: Browser):
    """With the renderer stopped (test.sh), a save still saves: the editor
    says it wasn't rendered, and offers a render now, which fails too; the
    public read has the page, but its address has no file yet, a 404. A
    delete deletes, and says its file may remain. bob's sign-in from the
    first part, no new one."""
    ctx = browser.new_context(ignore_https_errors=True, storage_state=BOB)
    page = ctx.new_page()
    page.goto(f"{SITE}/admin/pages/new")
    page.wait_for_selector("#page-slug")
    page.fill("#page-slug", DOWN)
    page.fill("#page-title", "Published while down")
    page.fill("#page-description", "Saved while the renderer was down.")
    page.fill("#page-markdown", "Saved, not rendered.")
    page.click("#publish")
    page.wait_for_url(f"{SITE}/admin/pages/edit/{DOWN}")
    page.wait_for_selector("#page-status")
    assert page.inner_text("#page-status") == "Published"
    assert rendered(page) == "not-rendered", page.inner_text("#render-status")
    assert "not rendered" in page.inner_text("#render-status")
    page.click("#render-again")
    expect(page.locator("#render-again-result")).to_have_text("Still not rendered.")
    assert public(browser, DOWN) == 200, "the save didn't stand"
    assert direct(browser, DOWN)["status"] == 404

    page.goto(f"{SITE}/admin/pages/edit/{GONE}")
    page.wait_for_selector("#delete")
    page.click("#delete")
    page.click("#confirm-delete-yes")
    page.wait_for_selector("#editor-deleted")
    assert rendered(page) == "not-rendered", page.inner_text("#render-status")
    assert fetch(page, f"/api/pages/all/{GONE}")["status"] == 404
    assert public(browser, GONE) == 404
    # Its file stays until the renderer is back: the one stale case.
    assert direct(browser, GONE)["status"] == 200
    ctx.close()


@pytest.mark.before_restart
def test_write_and_read_a_note(browser: Browser):
    ctx = browser.new_context(ignore_https_errors=True, storage_state=ALICE)
    page = ctx.new_page()
    page.goto(f"{SITE}/me")
    created = fetch(page, "/api/whoami/notes", "POST", {"text": "written from a browser"})
    assert created["status"] == 201, created
    note = json.loads(created["text"])
    listed = fetch(page, "/api/whoami/notes")
    assert listed["status"] == 200, listed
    assert json.loads(listed["text"])["notes"][0]["id"] == note["id"], listed
    ctx.close()


@pytest.mark.before_restart
def test_cross_site_writes_refused(browser: Browser):
    """A write needs Origin equal to the gateway's own (#31)."""
    ctx = browser.new_context(ignore_https_errors=True, storage_state=ALICE)
    for headers in ({"Origin": "http://evil.example"}, {}):
        r = ctx.request.post(f"{SITE}/api/whoami/notes", data='{"text":"x"}',
                             headers={"Content-Type": "application/json", **headers}, max_redirects=0)
        assert r.status == 403, (headers, r.status, r.text())
    ctx.close()


@pytest.mark.before_restart
def test_outside_the_group(browser: Browser):
    """carol is in no group: she signs in, whoami refuses her, and the app
    shows it; the service decides, not the app. No admin area either."""
    ctx = browser.new_context(ignore_https_errors=True)
    page = ctx.new_page()
    sign_in(page, "carol")
    page.wait_for_selector("#me-refused")
    r = fetch(page, "/api/whoami/me")
    assert r["status"] == 403 and json.loads(r["text"]) == {"error": "not allowed"}, r
    assert json.loads(fetch(page, "/api/session")["text"])["groups"] == []
    page.goto(f"{SITE}/admin")
    page.wait_for_selector("#admin-refused")
    ctx.close()


@pytest.mark.before_restart
def test_concurrent_refresh(browser: Browser):
    """Once the access token is about to expire, 20 requests at once all
    succeed: one refreshes the session, the others wait for it. With rotation
    on, a second refresh with the same token would end the session (#32)."""
    ctx = browser.new_context(ignore_https_errors=True, storage_state=ALICE)
    page = ctx.new_page()
    page.goto(f"{SITE}/me")
    lifespan = int(os.environ["TOKEN_LIFESPAN"])
    time.sleep(max(lifespan - 30, 0) + 3)  # past the gateway's 30 s refresh margin
    # A distinct URL each, and no cache: Chromium's HTTP cache would otherwise
    # hold identical GETs back until the first one finishes, and nothing would
    # overlap.
    results = page.evaluate(
        """async (url) => Promise.all(Array.from({ length: 20 }, (_, i) =>
            fetch(`${url}?n=${i}`, { redirect: "manual", cache: "no-store" })
              .then(r => ({ status: r.status, type: r.type }))))""",
        f"{SITE}/api/whoami/me",
    )
    assert all(r == {"status": 200, "type": "basic"} for r in results), results
    ctx.storage_state(path=ALICE)
    ctx.close()


# --- After the restart ---------------------------------------------------------


@pytest.mark.after_restart
def test_renderer_back_repairs(browser: Browser):
    """The renderer's start rebuilt every page (test.sh started it again): the
    page saved while it was down is served, and the one deleted then is gone.
    A render on request now succeeds, in the editor too."""
    assert direct(browser, DOWN) == {"status": 200, "title": "Published while down · namuroh",
                                     "og_title": "Published while down", "og_url": f"{SITE}/{DOWN}",
                                     "text": "Saved, not rendered."}
    assert direct(browser, GONE)["status"] == 404
    ctx = browser.new_context(ignore_https_errors=True, storage_state=BOB)
    page = ctx.new_page()
    page.goto(f"{SITE}/admin/pages/edit/{DOWN}")
    page.wait_for_selector("#page-status")
    r = fetch(page, f"/api/pages/all/{DOWN}/render", "POST")
    assert r["status"] == 200 and json.loads(r["text"]) == {"rendered": True}, r
    etag = fetch(page, f"/api/pages/all/{DOWN}")["etag"]
    r = fetch(page, f"/api/pages/all/{DOWN}", "DELETE", None, {"If-Match": etag})
    assert r["status"] == 200 and json.loads(r["text"]) == {"rendered": True}, r
    assert direct(browser, DOWN)["status"] == 404
    ctx.close()


@pytest.mark.after_restart
def test_old_releases_page_finds_its_assets(browser: Browser):
    """test.sh rewrote about's file as an older release's would be: naming a
    script this release's image doesn't have, which only the volume keeps.
    It's served from there, cached as any asset, and the app takes over."""
    ctx = browser.new_context(ignore_https_errors=True)
    page = ctx.new_page()
    errors = []
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.on("pageerror", lambda e: errors.append(str(e)))
    scripts = []
    page.on("response", lambda r: scripts.append((r.url, r.status)) if r.request.resource_type == "script" else None)
    page.goto(f"{SITE}/about")
    page.wait_for_selector("#sign-in")
    assert scripts == [(f"{SITE}/assets/index-oldrelease.js", 200)], scripts
    r = ctx.request.get(f"{SITE}/assets/index-oldrelease.js")
    assert r.status == 200 and r.headers["cache-control"] == "public, max-age=31536000, immutable", r.headers
    assert ctx.request.get(f"{SITE}/assets/index-never-released.js").status == 404
    assert [e for e in errors if "status of 401" not in e] == [], errors
    ctx.close()


@pytest.mark.after_restart
def test_session_survives_restart(browser: Browser):
    """The gateway and Redis were restarted: alice is still signed in (#33)."""
    ctx = browser.new_context(ignore_https_errors=True, storage_state=ALICE)
    page = ctx.new_page()
    # The saved state holds Keycloak's cookie too, which would sign alice back
    # in without a password; so no request may reach Keycloak at all.
    to_keycloak = []
    page.on("request", lambda r: r.url.startswith(KEYCLOAK) and to_keycloak.append(r.url))
    page.goto(f"{SITE}/api/whoami/me")
    assert page.url == f"{SITE}/api/whoami/me", page.url
    assert not to_keycloak, f"the session was lost and remade through Keycloak: {to_keycloak}"
    assert body_json(page)["namuroh_uid"] == (STATE / "alice-uid").read_text()
    ctx.close()


@pytest.mark.after_restart
def test_sign_out(browser: Browser):
    """The app's sign-out ends the gateway's session and Keycloak's: the app
    offers a sign-in again, whoami's call gets 401, and the next sign-in
    shows Keycloak's password form."""
    ctx = browser.new_context(ignore_https_errors=True, storage_state=ALICE)
    page = ctx.new_page()
    page.goto(f"{SITE}/me")
    page.wait_for_selector("#uid")
    with page.expect_response(f"{SITE}/logout") as out:
        page.click("#sign-out")
    assert out.value.status == 200, out.value.status
    page.wait_for_url(f"{SITE}/")
    page.wait_for_selector("#sign-in")
    # Signing out on purpose isn't news: the home page shows no notice.
    assert page.locator("#signed-out-notice").count() == 0
    assert fetch(page, "/api/whoami/me")["status"] == 401
    page.goto(f"{SITE}/login?return_to=%2Fme")
    assert at_keycloak_form(page), page.url
    ctx.close()


@pytest.mark.after_restart
def test_back_channel_logout(browser: Browser):
    """Ending alice's Keycloak sessions from Keycloak's admin API ends her
    gateway session too (#29). The app, still open, finds out at its next
    call: a move to /me lands on the home page with the notice, in place."""
    ctx = browser.new_context(ignore_https_errors=True)
    page = ctx.new_page()
    sign_in(page, "alice")
    admin = ctx.request.post(f"{KEYCLOAK_DIRECT}/realms/master/protocol/openid-connect/token", form={
        "grant_type": "password", "client_id": "admin-cli",
        "username": "bootstrap-admin", "password": os.environ["KC_BOOTSTRAP_ADMIN_PASSWORD"],
    }).json()["access_token"]
    auth = {"Authorization": f"Bearer {admin}"}
    uid = json.loads(fetch(page, "/api/whoami/me")["text"])["namuroh_uid"]
    r = ctx.request.post(f"{KEYCLOAK_DIRECT}/admin/realms/namuroh/users/{uid}/logout", headers=auth)
    assert r.status == 204, (r.status, r.text())
    # Keycloak calls the gateway on its own schedule: wait until the gateway
    # answers 401, for up to 10 s.
    for _ in range(40):
        if fetch(page, "/api/whoami/me")["status"] == 401:
            break
        time.sleep(0.25)
    # 401, not a redirect, so the gateway's session is gone.
    assert fetch(page, "/api/whoami/me")["status"] == 401, "still signed in at the gateway"

    # The app still thinks alice is signed in. Home, then /me, both inside
    # the app: whoami's 401 sends her home with the notice, no page loaded.
    page.wait_for_selector("#sign-out")
    documents = []
    page.on("request", lambda q: q.resource_type == "document" and documents.append(q.url))
    page.click("nav >> text=Home")
    page.wait_for_selector("#home")
    page.click("#nav-me")
    page.wait_for_selector("#signed-out-notice")
    assert page.url == f"{SITE}/", page.url
    assert page.get_attribute("#notice-sign-in", "href") == "/login?return_to=%2Fme"
    page.wait_for_selector("#sign-in")
    assert page.locator("#sign-out").count() == 0
    assert documents == [], documents
    ctx.close()


# --- A sign-in the gateway no longer knows (#155) --------------------------------
# Keycloak's form outlives the gateway's record of a started sign-in (the
# state, 10 minutes), so a slow sign-in, an old tab, or a form submitted twice
# reaches /callback with a state the gateway doesn't know. Each starts the
# sign-in again at /login; with a Keycloak session it finishes at once.

CALLBACK = re.compile(re.escape(SITE) + r"/callback\?")


def answer(r) -> tuple:
    """A /callback response as (status, Location), or (status, body) when
    it isn't a redirect."""
    if 300 <= r.status < 400:
        return (r.status, r.headers.get("location"))
    return (r.status, r.text())


def callbacks(page: Page) -> list:
    """The gateway's answers to /callback, in order: (status, Location)."""
    seen = []
    page.on("response", lambda r: CALLBACK.match(r.url) and seen.append((r.status, r.headers.get("location"))))
    return seen


def signed_in(page: Page) -> None:
    """The gateway has a session: whoami answers without a trip to Keycloak."""
    page.goto(f"{SITE}/api/whoami/me")
    assert page.url == f"{SITE}/api/whoami/me", page.url
    assert UUID.match(body_json(page)["namuroh_uid"])


@pytest.mark.after_restart
def test_unknown_state_starts_again(browser: Browser):
    """The state is unknown when the form is submitted, as after 10 minutes: the
    gateway sends the browser to /login, and Keycloak, whose session the
    password just started, sends it straight back, signed in. Then the used
    callback, replayed in a browser without Keycloak's session, stops at
    Keycloak's form: a forged or replayed callback can't repeat on its own."""
    ctx = browser.new_context(ignore_https_errors=True)
    page = ctx.new_page()
    seen = callbacks(page)
    requested = []
    page.on("request", lambda r: CALLBACK.match(r.url) and requested.append(r.url))

    # The gateway's sign-in, with a state it never kept, as one that expired.
    start = ctx.request.get(f"{SITE}/login", max_redirects=0)
    assert start.status == 303, start.status
    forged = re.sub(r"([?&]state=)[^&]*", r"\1expired-state", start.headers["location"])
    page.goto(forged)
    assert at_keycloak_form(page), page.url
    page.fill("#username", "alice")
    page.fill("#password", PASSWORD)
    with page.expect_response(CALLBACK) as first:
        page.click("#kc-login")
    assert answer(first.value) == (303, "/login")
    page.wait_for_url(f"{SITE}/")  # return_to is lost with the state
    assert len(seen) == 2 and seen[1][0] == 303, seen
    signed_in(page)
    used = requested[-1]
    ctx.close()

    fresh = browser.new_context(ignore_https_errors=True)
    page = fresh.new_page()
    seen = callbacks(page)
    page.goto(used)
    assert at_keycloak_form(page), page.url
    assert seen == [(303, "/login")], seen
    fresh.close()


@pytest.mark.after_restart
def test_form_submitted_twice_starts_again(browser: Browser):
    """The same form submitted again after it signed in, as from an old tab:
    Keycloak answers already_logged_in, sent as temporarily_unavailable with
    authentication_expired, and the gateway starts the sign-in again."""
    ctx = browser.new_context(ignore_https_errors=True)
    page = ctx.new_page()
    # Back to a gateway path, not the app's: the app's CSP (form-action
    # 'self') would refuse the form below, which posts to Keycloak.
    page.goto(f"{SITE}/login?return_to=%2Fapi%2Fwhoami%2Fme")
    assert at_keycloak_form(page), page.url
    action = page.get_attribute("#kc-form-login", "action")
    page.fill("#username", "alice")
    page.fill("#password", PASSWORD)
    page.click("#kc-login")
    page.wait_for_url(f"{SITE}/api/whoami/me")

    with page.expect_response(CALLBACK) as first:
        page.evaluate(
            """([action, user, password]) => {
                const f = document.createElement("form");
                f.method = "post"; f.action = action;
                for (const [k, v] of [["username", user], ["password", password]]) {
                    const i = document.createElement("input"); i.name = k; i.value = v; f.appendChild(i);
                }
                document.body.appendChild(f); f.submit();
            }""",
            [action, "alice", PASSWORD],
        )
    url = first.value.url
    assert "error=temporarily_unavailable" in url and "error_description=authentication_expired" in url, url
    assert answer(first.value) == (303, "/login")
    page.wait_for_url(f"{SITE}/")
    signed_in(page)
    ctx.close()
