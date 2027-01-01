"""The app's checks, signed out (ADR 0018, ADR 0019): pre-rendered files,
published pages' files, hydration, headers, real 404s, the trailing-slash
redirect, the admin shell, the split between the app and the gateway at
Caddy, the public reads, quake watch's screen (ADR 0024), the stylesheet,
the seal and the favicons (ADR 0023), and what is compressed and what isn't
(#259). Run by test.sh with test_browser.py's first part; its sign-ins are
there, and the lottery calculator's screen in test_lottery.py,
test_lottery_start.py and test_lottery_cards.py.
Environment: as test_browser.py's.
"""

import gzip
import http.client
import json
import os
import re
import ssl
import time
from datetime import datetime
from urllib.parse import parse_qs, urlsplit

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
    indexed; the app renders it, and signed out, sends the visitor home with
    a notice and a sign-in back to it."""
    ctx = browser.new_context(ignore_https_errors=True)
    page = ctx.new_page()
    r = page.goto(f"{SITE}/admin/users/42")
    assert r.status == 200, r.status
    html = r.text()
    assert 'id="admin' not in html, "the shell should hold no rendered route"
    assert '<meta name="robots" content="noindex" />' in html
    page.wait_for_url(f"{SITE}/")
    page.wait_for_selector("#signed-out-notice")
    assert page.get_attribute("#notice-sign-in", "href") == "/login?return_to=%2Fadmin%2Fusers%2F42"
    assert page.title() == "Home · namuroh"
    ctx.close()


# Counts the documents a tab loads, across loads; one means no reload.
COUNT_LOADS = """
sessionStorage.setItem("loads", String(Number(sessionStorage.getItem("loads") || 0) + 1));
"""


def test_signed_out_goes_home_with_a_notice(browser: Browser):
    """Signed out (decided 2026-12-17), a page that needs sign-in sends the
    visitor to the home page in place, with no reload, and a dismissible
    notice whose sign-in returns to that page. Home itself shows no notice, signed out."""
    ctx = browser.new_context(ignore_https_errors=True)
    ctx.add_init_script(COUNT_LOADS)
    page = ctx.new_page()
    errors = watch_errors(page)
    page.goto(f"{SITE}/")
    page.wait_for_selector("#sign-in")
    assert page.locator("#signed-out-notice").count() == 0
    page.goto(f"{SITE}/me?tab=notes")
    page.wait_for_url(f"{SITE}/")
    notice = page.wait_for_selector("#signed-out-notice")
    assert notice.inner_text().startswith("You've been signed out."), notice.inner_text()
    assert page.get_attribute("#notice-sign-in", "href") == "/login?return_to=%2Fme%3Ftab%3Dnotes"
    assert page.inner_text("#home") == "namuroh"
    assert page.title() == "Home · namuroh"
    assert page.evaluate("sessionStorage.getItem('loads')") == "2", "the move home reloaded the page"
    page.click("#notice-dismiss")
    assert page.locator("#signed-out-notice").count() == 0
    assert unexpected(errors, 401) == [], errors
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
    # answer 404.
    r = ctx.request.get(f"{SITE}/logout", max_redirects=0)
    assert r.status == 405, (r.status, r.headers)
    r = ctx.request.get(f"{SITE}/me")
    assert r.status == 200 and r.headers["content-type"].startswith("text/html"), r.headers
    assert re.search(r"/assets/index-[\w-]+\.js", r.text()), "not the app's file"
    ctx.close()


def test_public_page_through_the_gateway(browser: Browser):
    """A published page is public (Stage 2): the gateway forwards
    GET /api/pages/published/{slug} with no session and no token. Everything else
    of the pages service still needs sign-in: 401 signed out."""
    ctx = browser.new_context(ignore_https_errors=True)
    r = ctx.request.get(f"{SITE}/api/pages/published/about", max_redirects=0)
    assert r.status == 200 and r.headers["content-type"] == "application/json", (r.status, r.text())
    page = r.json()
    assert page["slug"] == "about" and page["title"] == "About", page
    assert "\n# What is here\n" in page["markdown"], page
    assert r.headers["cache-control"] == "no-cache", r.headers
    assert "set-cookie" not in r.headers, r.headers
    assert ctx.request.head(f"{SITE}/api/pages/published/about").status == 200
    for path, status in (("/api/pages/published/no-such-page", 404), ("/api/pages/published/admin", 400),
                         ("/api/pages/published/Not_A_Slug", 400), ("/api/pages/published/about/x", 401),
                         ("/api/pages/all", 401), ("/api/pages/all/about", 401),
                         # The published list is the renderer's, inside the network: not public here.
                         ("/api/pages/published", 401), ("/api/pages/published?after=about", 401),
                         ("/api/pages/all/about/render", 401),
                         # The old paths are gone: not public, like any unknown path.
                         ("/api/pages/pages/about", 401), ("/api/pages/pages", 401)):
        # Dot segments the browser resolves before sending: test.sh sends them as is.
        r = ctx.request.get(f"{SITE}{path}", max_redirects=0)
        assert r.status == status, (path, r.status, r.text())
    # Not a write: only GET and HEAD are public, on /published/* alone.
    # Editing's writes need sign-in, whatever the conditions sent.
    page = {"title": "t", "description": "d", "markdown": "m", "published": True}
    for method, path in (("PUT", "/api/pages/published/about"), ("DELETE", "/api/pages/published/about"),
                         ("PUT", "/api/pages/all/about"), ("DELETE", "/api/pages/all/about"),
                         ("PUT", "/api/pages/all/signed-out-page")):
        for conditions in ({}, {"If-Match": '"1"'}, {"If-None-Match": "*"}):
            r = ctx.request.fetch(f"{SITE}{path}", method=method, data=json.dumps(page), max_redirects=0,
                                  headers={"Content-Type": "application/json", "Origin": SITE, **conditions})
            assert r.status == 401 and r.json() == {"error": "not signed in"}, (method, path, r.status, r.text())
    assert ctx.request.get(f"{SITE}/api/pages/published/signed-out-page").status == 404
    ctx.close()


def test_quakes_are_public_through_the_gateway(browser: Browser):
    """Quake watch's list is public (Stage 3, slice 1): the gateway forwards
    GET /api/quakes/recent, query and all, with no session and no token, and
    the job has filled it from the stand-in feed (never USGS). Every other
    path of the service is the gateway's 401, signed out: the public read is
    /recent alone, not /* (ADR 0020); the old path, /quakes, is unknown."""
    ctx = browser.new_context(ignore_https_errors=True)
    deadline = time.monotonic() + 60
    while True:
        r = ctx.request.get(f"{SITE}/api/quakes/recent?limit=5", max_redirects=0)
        assert r.status == 200 and r.headers["content-type"] == "application/json", (r.status, r.text())
        body = r.json()
        if body.get("as_of") or time.monotonic() > deadline:
            break
        time.sleep(1)
    assert body["as_of"] and body["source_generated"], body
    assert len(body["quakes"]) == 5 and body["next"], body
    assert r.headers["cache-control"] == "public, max-age=60", r.headers
    assert "set-cookie" not in r.headers, r.headers
    nxt = ctx.request.get(f"{SITE}/api/quakes/recent?limit=5&cursor={body['next']}").json()
    assert {q["id"] for q in nxt["quakes"]}.isdisjoint(q["id"] for q in body["quakes"]), nxt
    big = ctx.request.get(f"{SITE}/api/quakes/recent?min_magnitude=4.5&limit=500").json()
    assert big["quakes"] and all(q["magnitude"] >= 4.5 for q in big["quakes"]), big
    assert ctx.request.head(f"{SITE}/api/quakes/recent").status == 200
    bad = ctx.request.get(f"{SITE}/api/quakes/recent?limit=501", max_redirects=0)
    assert bad.status == 400 and "error" in bad.json(), (bad.status, bad.text())
    not_signed_in = {"error": "not signed in"}
    for path in ("/api/quakes/quakes", "/api/quakes/recent/x", "/api/quakes/places",
                 "/api/quakes/feed", "/api/quakes/places/1/recent",
                 "/api/quakes/recent/../feed"):
        r = ctx.request.get(f"{SITE}{path}", max_redirects=0)
        assert r.status == 401 and r.json() == not_signed_in, (path, r.status, r.text())
    for method in ("POST", "PUT", "DELETE"):
        r = ctx.request.fetch(f"{SITE}/api/quakes/recent", method=method, max_redirects=0,
                              headers={"Origin": SITE})
        assert r.status == 401 and r.json() == not_signed_in, (method, r.status, r.text())
    ctx.close()


def test_lottery_is_public_through_the_gateway(browser: Browser):
    """The lottery's six reads are public (Stage 4): the gateway forwards
    each, query and all, with no session and no token. Every other path of
    the service, and every other method, is the gateway's 401, signed out:
    PUBLIC_READS names the six, never /games/*/* (ADR 0025)."""
    ctx = browser.new_context(ignore_https_errors=True)
    api = f"{SITE}/api/lottery"
    game = "/games/powerball"
    reads = ("/games", game, f"{game}/value?jackpot=1000000000", f"{game}/curve", f"{game}/payout?jackpot=1000000000",
             "/current")
    answers = {}
    for path in reads:
        r = ctx.request.get(f"{api}{path}", max_redirects=0)
        assert r.status == 200 and r.headers["content-type"] == "application/json", (path, r.status, r.text())
        assert r.headers["cache-control"] == "public, max-age=300", (path, r.headers)
        assert "set-cookie" not in r.headers, (path, r.headers)
        assert ctx.request.head(f"{api}{path}").status == 200, path
        answers[path] = r.json()
    games, rules, value, curve, payout, current = answers.values()
    assert {g["game"] for g in games["games"]} == {"powerball", "mega-millions"}, games
    assert [t["rank"] for t in rules["tiers"]] == list(range(1, 10)), rules
    assert value["jackpot"] == payout["jackpot"] == 1_000_000_000, (value, payout)
    # The query reaches the service whole.
    r = ctx.request.get(f"{api}{game}/curve?min_jackpot=100000000&max_jackpot=900000000&points=3")
    assert [p["jackpot"] for p in r.json()["points"]] == [100_000_000, 500_000_000, 900_000_000], r.text()
    assert len(curve["points"]) == 50, curve

    # The current jackpots, which the service's job reads from the stand-in
    # (tools/fixtures/lottery_feed.py) as it starts, valued as /value does.
    until = time.monotonic() + 30
    while len(current["games"]) < 2:
        assert time.monotonic() < until, current
        time.sleep(0.5)
        current = ctx.request.get(f"{api}/current").json()
    assert current["source"] == "California Lottery", current
    assert [(g["name"], g["jackpot"], g["cash"]) for g in current["games"]] == [
        ("Mega Millions", 87_000_000, 38_500_000), ("Powerball", 234_000_000, 101_000_000)], current
    for g in current["games"]:
        at = f"on={g['draw_date']}&jackpot={g['jackpot']}&cash={g['cash']}"
        value = ctx.request.get(f"{api}/games/{g['game']}/value?{at}").json()
        assert g["total"] == value["total"], (g, value)

    # An answer to a request with other income is for no cache to keep, and
    # neither is a refusal: no-store reaches the browser as the service sent it.
    for path in (f"{game}/value?jackpot=1000000000&income=50000", f"{game}/curve?income=50000",
                 f"{game}/payout?jackpot=1000000000&income=50000"):
        for r in (ctx.request.get(f"{api}{path}"), ctx.request.head(f"{api}{path}")):
            assert r.status == 200 and r.headers["cache-control"] == "no-store", (path, r.status, r.headers)
    for path, status in ((f"{game}/value?jackpot=1000000000&income=-1", 400), (f"{game}/value", 400),
                         ("/games/no-such-game", 404), ("/games/No_Such_Game", 400)):
        r = ctx.request.get(f"{api}{path}", max_redirects=0)
        assert r.status == status and "error" in r.json(), (path, r.status, r.text())
        assert r.headers["cache-control"] == "no-store", (path, r.headers)

    not_signed_in = {"error": "not signed in"}
    for path in (f"{game}/draws", f"{game}/value/x", f"{game}/value/", "/games/", f"{game}/", "/game", "/tickets",
                 "/tickets/powerball", "/healthz", "/games/../tickets", f"{game}/value/../../../tickets",
                 "/current/", "/current/powerball", "/feed"):
        r = ctx.request.get(f"{api}{path}", max_redirects=0)
        assert r.status == 401 and r.json() == not_signed_in, (path, r.status, r.text())
    for path in reads:
        for method in ("POST", "PUT", "DELETE"):
            r = ctx.request.fetch(f"{api}{path}", method=method, max_redirects=0, headers={"Origin": SITE})
            assert r.status == 401 and r.json() == not_signed_in, (method, path, r.status, r.text())
    ctx.close()


def recent_params(url: str) -> dict:
    return {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}


def instant(text: str) -> float:
    """One of the contract's date-times, in seconds since the epoch."""
    return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()


def since_hours_ago(params: dict) -> float:
    return (time.time() - instant(params["since"])) / 3600


def listed(page: Page, request) -> tuple[list[str], dict]:
    """The rows the screen lists once its answer to `request` is in, and the
    answer: the same quakes, in order."""
    body = request.response().json()
    page.wait_for_selector("#quakes-results:not([aria-busy])")
    ids = page.eval_on_selector_all("#quake-list > li.quake", "els => els.map(e => e.dataset.id)")
    return ids, body


def test_quakes_with_scripts_off(browser: Browser):
    """ADR 0024: /quakes is pre-rendered. With scripts off, the file alone
    says the list needs JavaScript, with USGS's own list; the filters and
    the empty list are hidden, by (scripting: none)."""
    ctx = browser.new_context(ignore_https_errors=True, java_script_enabled=False)
    page = ctx.new_page()
    r = page.goto(f"{SITE}/quakes")
    assert r.status == 200, r.status
    assert page.title() == "Quake watch · namuroh"
    assert page.is_visible("#quakes-noscript"), "the scripts-off note is hidden"
    assert "JavaScript, which is off" in page.inner_text("#quakes-noscript")
    assert page.get_attribute("#quakes-noscript a", "href") == "https://earthquake.usgs.gov/earthquakes/map/"
    for hidden in ("#quakes-filters", "#quakes-results", "#quakes-map"):
        assert not page.is_visible(hidden), f"{hidden} shows with scripts off"
    assert page.get_attribute("#nav-quakes", "aria-current") == "page"
    ctx.close()


def test_quakes_has_no_notice(browser: Browser):
    """ADR 0024, revised 2026-12-31: quake watch carries no notice, in its file,
    its description or its live screen, and keeps the credit USGS asks for."""
    ctx = browser.new_context(ignore_https_errors=True)
    page = ctx.new_page()
    file = page.goto(f"{SITE}/quakes").text()
    page.wait_for_selector("#quake-list > li.quake")
    assert page.get_attribute('meta[name="description"]', "content") == (
        "Recent earthquakes worldwide, from the U.S. Geological Survey's public feed.")
    for where, html in (("the file", file), ("the live screen", page.inner_html("#quakes"))):
        found = re.search(r"notice-disclaimer|>\s*Notice\s*<|purposes only|safety decisions|local authorities", html)
        assert found is None, f"{where} has a notice: {found and found.group(0)}"
    assert "Data: U.S. Geological Survey" in page.inner_text(".quakes-credit")
    ctx.close()


def test_quakes_lists_and_filters(browser: Browser):
    """With scripts on, /quakes lists the stand-in feed's quakes from GET
    /api/quakes/recent, a dot each on the map: 4.5 and up, worldwide, in the
    past day, by default. Each filter changes the request and the address;
    an empty region offers all magnitudes, a region's box crosses the
    antimeridian as the contract allows, and a longer period keeps the
    shorter one's list and adds only older quakes. A direct visit applies
    the address's filters."""
    ctx = browser.new_context(ignore_https_errors=True)
    page = ctx.new_page()
    errors = watch_errors(page)
    recent = lambda r: r.url.startswith(f"{SITE}/api/quakes/recent?")
    with page.expect_request(recent) as req:
        page.goto(f"{SITE}/quakes")
    first = recent_params(req.value.url)
    assert {k: first[k] for k in ("min_magnitude", "limit")} == {"min_magnitude": "4.5", "limit": "50"}, first
    assert not {"min_latitude", "max_latitude", "min_longitude", "max_longitude", "cursor"} & first.keys(), first
    assert 23.9 < since_hours_ago(first) < 24.1, first
    ids, body = listed(page, req.value)
    assert ids and ids == [q["id"] for q in body["quakes"]], (ids, body)
    assert all(q["magnitude"] >= 4.5 for q in body["quakes"]), body
    assert page.locator(".map .dot").count() == len(ids)
    assert page.inner_text("#quakes-count") == f"Showing {len(ids)} quakes"
    assert page.get_attribute(f"#q-{ids[0]}", "href") == body["quakes"][0]["url"]

    # Alaska, at 4.5 and up: none in the stand-in's day, so the empty state,
    # and its region drawn on the map.
    with page.expect_request(recent) as req:
        page.select_option("#f-region", "alaska")
    alaska = recent_params(req.value.url)
    assert [alaska[k] for k in ("min_latitude", "max_latitude", "min_longitude", "max_longitude")] == ["50", "72", "165", "-129"], alaska
    assert page.url == f"{SITE}/quakes?region=alaska"
    ids, body = listed(page, req.value)
    assert ids == [] and body["quakes"] == [], body
    assert page.is_visible("#quakes-empty") and page.locator(".map .region").count() == 1
    # Its link widens the magnitude, and keeps the region.
    with page.expect_request(recent) as req:
        page.click("#quakes-empty >> text=all magnitudes")
    day = recent_params(req.value.url)
    assert day["min_magnitude"] == "2.5", day
    assert page.url == f"{SITE}/quakes?region=alaska&min_magnitude=2.5"
    ids, body = listed(page, req.value)
    assert ids and all(q["longitude"] >= 165 or q["longitude"] <= -129 for q in body["quakes"]), body
    # The period.
    with page.expect_request(recent) as req:
        page.select_option("#f-period", "week")
    week = recent_params(req.value.url)
    assert 167.9 < since_hours_ago(week) < 168.1 and week["min_magnitude"] == "2.5", week
    assert page.url == f"{SITE}/quakes?region=alaska&min_magnitude=2.5&period=week"
    week_ids, week_body = listed(page, req.value)
    assert week_ids == [q["id"] for q in week_body["quakes"]], (week_ids, week_body)
    # The week keeps the day's list, in order, and adds only quakes from
    # before the day's since, as the contract has it (#280). Whether it
    # adds any depends on when the job last fetched: the sample's 3.8 at
    # the Rat Islands is 23.94 hours older than the feed's generated time,
    # so it's in the day only for about 3 minutes after each fetch. Times
    # compare within one copy of the feed: a fetch between the two answers
    # would move every time on.
    assert week_body["source_generated"] == body["source_generated"], (body, week_body)
    assert week_ids[:len(ids)] == ids, (ids, week_ids)
    assert all(instant(q["time"]) < instant(day["since"]) for q in week_body["quakes"][len(ids):]), (day, week_body)

    # A direct visit: the address's filters, applied once the app runs.
    with page.expect_request(recent) as req:
        page.goto(f"{SITE}/quakes?region=japan&min_magnitude=6&period=month")
    japan = recent_params(req.value.url)
    assert [japan[k] for k in ("min_magnitude", "min_latitude", "max_latitude", "min_longitude", "max_longitude")] == ["6", "24", "46", "122", "150"], japan
    assert 719.9 < since_hours_ago(japan) < 720.1, japan
    listed(page, req.value)
    assert [page.input_value(f) for f in ("#f-region", "#f-magnitude", "#f-period")] == ["japan", "6", "month"]
    assert unexpected(errors, 401) == [], errors
    ctx.close()


def test_quakes_sets_no_style_attribute(browser: Browser):
    """ADR 0023 and 0024: no style attribute, in /quakes's file or in the
    page the app makes of it: the list, the map's dots, a row's current dot
    on hover and focus, and a region's box. The CSP refuses an inline style
    in HTML; a style the app set through the DOM would slip past it."""
    inline_style = re.compile(r"<[a-z][^>]*\sstyle=|<style[\s>]", re.I)
    ctx = browser.new_context(ignore_https_errors=True)
    r = ctx.request.get(f"{SITE}/quakes")
    match = inline_style.search(r.text())
    assert match is None, match and match.group(0)
    page = ctx.new_page()
    errors = watch_errors(page)
    page.goto(f"{SITE}/quakes?min_magnitude=2.5")
    page.wait_for_selector("#quake-list > li.quake")
    first = page.locator("#quake-list > li.quake").first
    first.hover()
    page.wait_for_selector(".map .dot.is-current")
    page.focus("#quake-list a.quake-where")
    page.select_option("#f-region", "alaska")
    page.wait_for_selector(".map .region")
    page.wait_for_selector("#quakes-results:not([aria-busy])")
    styled = page.evaluate("() => [...document.querySelectorAll('[style]')].map(e => e.outerHTML.slice(0, 120))")
    assert styled == [], styled
    assert page.evaluate("() => document.querySelectorAll('style').length") == 0
    assert unexpected(errors, 401) == [], errors
    ctx.close()


def preview(page: Page) -> dict:
    """What a link-preview bot reads from the document: no script run."""
    meta = page.evaluate("""() => Object.fromEntries([...document.querySelectorAll(
        'meta[property^="og:"], meta[name="description"], meta[name="twitter:card"]')].map(
        m => [m.getAttribute("property") || m.getAttribute("name"), m.getAttribute("content")]))""")
    meta["title"] = page.title()
    canonical = page.locator('link[rel="canonical"]')
    meta["canonical"] = canonical.get_attribute("href") if canonical.count() else None
    return meta


def test_published_page_is_prerendered(browser: Browser):
    """A direct visit to a published page returns its pre-rendered file with
    200 (ADR 0019): what a link-preview bot or a search engine reads, with no
    script run. Its own title, description, Open Graph tags and canonical
    link; the content in the HTML, its Markdown rendered by the app's own
    components (title as h1, headings from h2); and the page as data."""
    ctx = browser.new_context(ignore_https_errors=True, java_script_enabled=False)
    page = ctx.new_page()
    r = page.goto(f"{SITE}/about")
    assert r.status == 200, r.status
    assert r.headers["content-type"].startswith("text/html"), r.headers
    assert r.headers["cache-control"] == "no-cache", r.headers
    api = ctx.request.get(f"{SITE}/api/pages/published/about").json()
    assert preview(page) == {
        "title": "About · namuroh",
        "description": api["description"],
        "og:site_name": "namuroh",
        "og:type": "article",
        "og:title": "About",
        "og:description": api["description"],
        "og:url": f"{SITE}/about",
        "twitter:card": "summary",
        "canonical": f"{SITE}/about",
    }, preview(page)
    assert page.inner_text("#page h1") == "About"
    assert page.inner_text("#page h2") == "What is here"
    assert page.locator("#page li strong").first.inner_text() == "Pages"
    data = json.loads(page.locator("script#page-data").text_content())
    assert data == api, (data, api)
    ctx.close()


# Records, from the document's first byte, every #page article the DOM loses.
WATCH_PAGE = WATCH_HOME.replace("__homeRemoved", "__pageRemoved").replace('"home"', '"page"').replace("#home", "#page")


def test_published_page_hydrates_with_no_fetch(browser: Browser):
    """With scripts on, the app takes over the pre-rendered page in place,
    from the data its file carries: no fetch of the page, and no node of it
    replaced. The app then runs as anywhere: it asks who is signed in."""
    ctx = browser.new_context(ignore_https_errors=True)
    ctx.add_init_script(WATCH_PAGE)
    page = ctx.new_page()
    errors = watch_errors(page)
    requests = []
    page.on("request", lambda q: requests.append((q.resource_type, q.url)))
    page.goto(f"{SITE}/about")
    page.wait_for_selector("#sign-in")
    page.wait_for_load_state("networkidle")
    assert page.inner_text("#page h1") == "About"
    assert page.title() == "About · namuroh"
    assert page.evaluate("window.__pageRemoved") == 0, "the pre-rendered page was replaced"
    assert [u for t, u in requests if "/api/pages/" in u] == [], requests
    assert ("fetch", f"{SITE}/api/session") in requests, requests
    assert unexpected(errors, 401) == [], errors
    ctx.close()


def test_not_found_file_needs_no_fetch(browser: Browser):
    """The not-found file carries a marker, so the app's first render at any
    address with no page matches it, with no fetch of the page."""
    ctx = browser.new_context(ignore_https_errors=True)
    page = ctx.new_page()
    errors = watch_errors(page)
    requests = []
    page.on("request", lambda q: requests.append(q.url))
    r = page.goto(f"{SITE}/no-such-page")
    assert r.status == 404, r.status
    page.wait_for_selector("#sign-in")
    page.wait_for_load_state("networkidle")
    assert page.inner_text("#not-found") == "Not found"
    assert [u for u in requests if "/api/pages/" in u] == [], requests
    assert unexpected(errors, 401, 404) == [], errors
    ctx.close()


def test_one_address_per_page(browser: Browser):
    """A trailing slash is redirected with 308 to the address without it,
    keeping the query: a page, a route and an unknown address alike. The
    volume's files are no address of their own."""
    ctx = browser.new_context(ignore_https_errors=True)
    for path, to in (("/about/", "/about"), ("/about/?ref=x", "/about?ref=x"), ("/me/", "/me"),
                     ("/no-such-page/", "/no-such-page"), ("/admin/pages/", "/admin/pages")):
        r = ctx.request.get(f"{SITE}{path}", max_redirects=0)
        assert r.status == 308, (path, r.status)
        assert r.headers["location"] in (to, f"{SITE}{to}"), (path, r.headers["location"])
    for path in ("/_published/pages/about.html", "/_published/pages/about", "/about.html", "/pages/about"):
        r = ctx.request.get(f"{SITE}{path}", max_redirects=0)
        assert r.status == 404, (path, r.status)
    ctx.close()


def test_move_to_a_page_in_the_app(browser: Browser):
    """Once the app runs, a move to a page loads no document: one fetch of
    its Markdown through the gateway. A slug with no page is the not-found
    page; an address that isn't a slug is not found with no fetch at all."""
    ctx = browser.new_context(ignore_https_errors=True)
    page = ctx.new_page()
    errors = watch_errors(page)
    page.goto(f"{SITE}/")
    page.wait_for_selector("#sign-in")
    requests = []
    page.on("request", lambda q: requests.append((q.resource_type, q.url)))

    def move(path: str) -> None:
        page.evaluate("""(href) => { const a = document.createElement("a"); a.href = href; a.id = "to";
                                     document.body.append(a); a.click(); a.remove(); }""", path)
        page.wait_for_url(f"{SITE}{path}")

    move("/about")
    page.wait_for_selector("#page")
    assert page.inner_text("#page h1") == "About"
    move("/no-such-page")
    page.wait_for_selector("#not-found")
    move("/Not_A_Slug")
    page.wait_for_selector("#not-found")
    assert [u for t, u in requests if t == "document"] == [], requests
    fetched = [u for t, u in requests if t == "fetch" and "/api/pages/" in u]
    assert fetched == [f"{SITE}/api/pages/published/about", f"{SITE}/api/pages/published/no-such-page"], fetched
    assert unexpected(errors, 401, 404) == [], errors
    ctx.close()


def test_stylesheet_with_scripts_off(browser: Browser):
    """#226's "done when" (ADR 0023): with scripts off, a pre-rendered page,
    the app's own or the renderer's, links the site's stylesheet, which loads
    as CSS and applies its tokens. And no HTML the app serves carries an
    inline style, which the CSP would refuse."""
    inline_style = re.compile(r"<[a-z][^>]*\sstyle=|<style[\s>]", re.I)
    ctx = browser.new_context(ignore_https_errors=True, java_script_enabled=False)
    page = ctx.new_page()
    sheets = []
    page.on("response", lambda r: sheets.append(r) if r.request.resource_type == "stylesheet" else None)
    for path in ("/", "/about"):
        sheets.clear()
        assert page.goto(f"{SITE}{path}").status == 200, path
        href = page.get_attribute('link[rel="stylesheet"]', "href")
        assert re.fullmatch(r"/assets/index-[\w-]+\.css", href or ""), (path, href)
        loaded = [(s.url, s.status, s.headers.get("content-type", "").split(";")[0]) for s in sheets]
        assert loaded == [(f"{SITE}{href}", 200, "text/css")], (path, loaded)
        # Applied: the page's ground is the tokens' paper, not the browser's.
        bg, token = page.evaluate("""() => [getComputedStyle(document.documentElement).backgroundColor,
            getComputedStyle(document.documentElement).getPropertyValue("--color-bg").trim()]""")
        assert re.fullmatch(r"#[0-9a-f]{6}", token), (path, token)
        assert bg == "rgb({}, {}, {})".format(*(int(token[i:i + 2], 16) for i in (1, 3, 5))), (path, bg, token)
    for path in ("/", "/me", "/quakes", "/lottery", "/about", "/no-such-page", "/admin/pages"):
        r = ctx.request.get(f"{SITE}{path}")
        assert r.headers["content-type"].startswith("text/html"), (path, r.headers)
        match = inline_style.search(r.text())
        assert match is None, (path, match and match.group(0))
    ctx.close()


# The seal's colors as computed, and the tokens they should be, as rgb().
SEAL_COLORS = """() => {
    const css = getComputedStyle(document.documentElement);
    const rgb = (hex) => `rgb(${[1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16)).join(", ")})`;
    const fill = (sel) => [...document.querySelectorAll(sel)].map((e) => getComputedStyle(e).fill);
    return {
        field: fill(".brand > svg.seal > .seal-field"),
        cut: fill(".brand > svg.seal > .seal-cut, .brand > svg.seal > .seal-cut > *"),
        want: { seal: rgb(css.getPropertyValue("--color-seal").trim()), onSeal: rgb(css.getPropertyValue("--color-on-seal").trim()) },
    };
}"""


def test_seal_in_the_top_bar(browser: Browser):
    """ADR 0023, revision 2026-12-29: the top bar's seal is an inline SVG,
    first in the brand link, hidden from assistive technology, so the link
    reads as the name alone. It arrives with the page, scripts off, in the
    renderer's files too, at 2.25rem; the tokens color it, light and dark:
    the field --color-seal, the cuts --color-on-seal."""
    tokens = {}
    for scheme in ("light", "dark"):
        ctx = browser.new_context(ignore_https_errors=True, java_script_enabled=False, color_scheme=scheme)
        page = ctx.new_page()
        for path in ("/", "/about", "/no-such-page"):
            page.goto(f"{SITE}{path}")
            seal = page.locator("header.site-header a.brand > svg.seal")
            assert seal.count() == 1, (scheme, path)
            assert seal.get_attribute("aria-hidden") == "true", (scheme, path)
            assert page.evaluate("document.querySelector('a.brand').firstElementChild.matches('svg.seal')"), path
            assert page.inner_text("a.brand").strip() == "namuroh", path
            box, rem = page.evaluate("""() => { const b = document.querySelector('svg.seal').getBoundingClientRect();
                return [[b.width, b.height], parseFloat(getComputedStyle(document.documentElement).fontSize)]; }""")
            assert box == [2.25 * rem] * 2, (scheme, path, box, rem)
            colors = page.evaluate(SEAL_COLORS)
            tokens[scheme] = want = colors["want"]
            assert colors["field"] == [want["seal"]] * 2, (scheme, path, colors)
            assert colors["cut"] and set(colors["cut"]) == {want["onSeal"]}, (scheme, path, colors)
        ctx.close()
    # The night's tokens differ from the day's, or the dark pass proved nothing.
    assert tokens["light"]["seal"] != tokens["dark"]["seal"], tokens
    assert tokens["light"]["onSeal"] != tokens["dark"]["onSeal"], tokens


def test_favicon(browser: Browser):
    """ADR 0023, revision 2026-12-29: every page and file the app serves,
    pre-rendered, the renderer's, the not-found file and the admin shell,
    links the seal as a hashed SVG favicon, which answers as SVG, cached a
    year like every asset. /favicon.ico, for clients that look there without
    a link, is the same seal at 16, 32 and 48 px, checked each visit."""
    ctx = browser.new_context(ignore_https_errors=True, java_script_enabled=False)
    page = ctx.new_page()
    hrefs = set()
    for path in ("/", "/me", "/quakes", "/lottery", "/about", "/no-such-page", "/admin/pages"):
        page.goto(f"{SITE}{path}")
        icons = page.eval_on_selector_all('link[rel="icon"]', "els => els.map(e => [e.getAttribute('href'), e.type])")
        assert len(icons) == 1, (path, icons)
        href, kind = icons[0]
        assert re.fullmatch(r"/assets/favicon-[\w-]+\.svg", href or "") and kind == "image/svg+xml", (path, icons)
        hrefs.add(href)
    assert len(hrefs) == 1, hrefs
    r = ctx.request.get(f"{SITE}{hrefs.pop()}")
    assert r.status == 200 and r.headers["content-type"].split(";")[0] == "image/svg+xml", (r.status, r.headers)
    assert r.headers["cache-control"] == "public, max-age=31536000, immutable", r.headers
    assert r.text().startswith('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1000 1000">'), r.text()[:200]

    r = ctx.request.get(f"{SITE}/favicon.ico")
    assert r.status == 200, r.status
    assert r.headers["content-type"] in ("image/vnd.microsoft.icon", "image/x-icon"), r.headers
    assert r.headers["cache-control"] == "no-cache", r.headers
    body = r.body()
    assert body[:6] == b"\0\0\1\0\3\0", body[:6]  # an icon file, three images
    assert [body[6 + 16 * k] for k in range(3)] == [16, 32, 48], body[:54]
    ctx.close()


# --- Compression (#259) ---------------------------------------------------------

KEYCLOAK = os.environ["KEYCLOAK"]
# What Chromium sends.
BROWSER_ENCODINGS = "gzip, deflate, br, zstd"
# The stack's certificates come from Caddy's own CA.
INSECURE = ssl.create_default_context()
INSECURE.check_hostname = False
INSECURE.verify_mode = ssl.CERT_NONE


def raw(url: str, accept_encoding: str | None = None, cookie: str | None = None) -> tuple[int, dict, bytes]:
    """A GET with no header but these (and Host), answered as sent: the body
    not decoded, unlike the browser's or Playwright's own requests, and each
    header's values joined, lower-case names."""
    u = urlsplit(url)
    conn = http.client.HTTPSConnection(u.hostname, u.port or 443, context=INSECURE, timeout=15)
    try:
        conn.putrequest("GET", u.path + (f"?{u.query}" if u.query else ""), skip_accept_encoding=True)
        if accept_encoding is not None:
            conn.putheader("Accept-Encoding", accept_encoding)
        if cookie is not None:
            conn.putheader("Cookie", cookie)
        conn.endheaders()
        r = conn.getresponse()
        body = r.read()
        headers = {k.lower(): ", ".join(r.headers.get_all(k)) for k in set(r.headers.keys())}
        return r.status, headers, body
    finally:
        conn.close()


def decoded(encoding: str, body: bytes) -> bytes | None:
    """The body decoded, where Python can: gzip, not Brotli."""
    return gzip.decompress(body) if encoding == "gzip" else None


def varies(headers: dict) -> bool:
    return "accept-encoding" in [v.strip().lower() for v in headers.get("vary", "").split(",")]


def assert_encodings(url: str, status: int, cases: dict, same_body: bool = True) -> None:
    """Each Accept-Encoding in `cases` gets the Content-Encoding it maps to
    (None: none), with `status` and Vary: Accept-Encoding every time, so a
    cache never gives one client's encoding to another. A compressed answer
    is smaller than the plain one, decodes to it, and has an ETag of its own
    when there's one."""
    code, plain_headers, plain = raw(url)
    assert code == status, (url, code)
    assert "content-encoding" not in plain_headers, (url, plain_headers)
    assert varies(plain_headers), (url, plain_headers)
    for accept, want in cases.items():
        code, headers, body = raw(url, accept)
        assert code == status, (url, accept, code)
        assert headers.get("content-encoding") == want, (url, accept, headers)
        assert varies(headers), (url, accept, headers)
        if want is None:
            assert not same_body or body == plain, (url, accept)
            continue
        assert len(body) < len(plain), (url, accept, len(body), len(plain))
        if same_body and (text := decoded(want, body)) is not None:
            assert text == plain, (url, accept)
        if "etag" in plain_headers:
            assert headers.get("etag") != plain_headers["etag"], (url, accept, headers)


def test_app_files_are_compressed():
    """#259: the app's server compresses every file it serves, for a browser
    that asks: they're public, the same for every visitor. The image's files
    (the hashed script, stylesheet and map, each pre-rendered route, the
    shell and the not-found page) were compressed at build time, so a
    browser gets Brotli; a published page, written at run time, is gzipped
    per request."""
    _, _, home = raw(f"{SITE}/")
    _, _, quakes = raw(f"{SITE}/quakes")
    script = re.search(r"/assets/index-[\w-]+\.js", home.decode()).group(0)
    sheet = re.search(r"/assets/index-[\w-]+\.css", home.decode()).group(0)
    land = re.search(r"/assets/land-[\w-]+\.svg", quakes.decode()).group(0)
    icon = re.search(r"/assets/favicon-[\w-]+\.svg", home.decode()).group(0)
    built = {None: None, "identity": None, "gzip": "gzip", "br": "br", BROWSER_ENCODINGS: "br"}
    for path in (script, sheet, land, icon, "/", "/quakes", "/lottery", "/me", "/admin/pages"):
        assert_encodings(f"{SITE}{path}", 200, built)
    assert_encodings(f"{SITE}/no-such-page", 404, built)
    published = {None: None, "identity": None, "gzip": "gzip", "zstd": None, BROWSER_ENCODINGS: "gzip"}
    assert_encodings(f"{SITE}/about", 200, published)
    # The compressed copies are no address of their own.
    for path in (f"{script}.br", f"{sheet}.gz", "/index.html.br", "/404.html.gz", "/_shell.html.br"):
        code, _, _ = raw(f"{SITE}{path}", BROWSER_ENCODINGS)
        assert code == 404, (path, code)


def test_public_reads_are_compressed():
    """#259: the gateway compresses a service's public reads, Brotli or gzip:
    forwarded with no session and no token, they're the same for every
    caller. Quake watch's list changes as its job runs, so only its encoding
    is compared."""
    cases = {None: None, "identity": None, "gzip": "gzip", "br": "br", BROWSER_ENCODINGS: "br"}
    assert_encodings(f"{SITE}/api/pages/published/about", 200, cases)
    deadline = time.monotonic() + 60
    while len(json.loads(raw(f"{SITE}/api/quakes/recent?limit=50")[2])["quakes"]) < 50:
        assert time.monotonic() < deadline, "the job hasn't filled the list"
        time.sleep(1)
    assert_encodings(f"{SITE}/api/quakes/recent?limit=50", 200, cases, same_body=False)
    code, headers, body = raw(f"{SITE}/api/quakes/recent?limit=50", "gzip")
    assert len(json.loads(gzip.decompress(body))["quakes"]) == 50, headers
    # Whether a cache may keep the answer goes through unchanged, compressed or not.
    for query, want in (("", "public, max-age=300"), ("?income=50000", "no-store")):
        url = f"{SITE}/api/lottery/games/powerball/curve{query}"
        assert_encodings(url, 200, cases)
        for accept in cases:
            assert raw(url, accept)[1]["cache-control"] == want, (url, accept)


def test_not_compressed_on_purpose():
    """#259, BREACH: an answer that holds a secret beside text from the
    request could leak the secret through its compressed size, so none is
    compressed, whatever the browser accepts. Keycloak's sign-in form holds
    the sign-in's own codes beside the username the request names. The
    gateway's sign-in, and everything under /api/ that isn't a public read,
    stay as sent too. Keycloak gzips its theme's files, the same for
    everyone, itself; the proxy adds the Vary: Accept-Encoding it leaves
    out."""
    for path in ("/login", "/callback?code=x&state=unknown", "/logout", "/healthz",
                 "/api/session", "/api/whoami/me", "/api/pages/all", "/api/nope/x", "/api/"):
        code, headers, _ = raw(f"{SITE}{path}", BROWSER_ENCODINGS)
        assert "content-encoding" not in headers, (path, code, headers)

    code, headers, _ = raw(f"{SITE}/login", BROWSER_ENCODINGS)
    assert code in (302, 303, 307) and headers["location"].startswith(f"{KEYCLOAK}/realms/namuroh/"), (code, headers)
    form = f"{headers['location']}&login_hint=chosen-by-the-request"
    for accept in ("gzip", "zstd", BROWSER_ENCODINGS):
        code, headers, body = raw(form, accept)
        assert code == 200 and headers["content-type"].startswith("text/html"), (accept, code, headers)
        assert "content-encoding" not in headers, (accept, headers)
    # Why: the request's text and the sign-in's codes, in one answer.
    page = body.decode()
    assert "chosen-by-the-request" in page and "session_code=" in page, page[:2000]

    themed = {None: None, "identity": None, "gzip": "gzip", "zstd": None, BROWSER_ENCODINGS: "gzip"}
    sheets = re.findall(r'href="(/resources/[^"]+\.css)"', page)
    assert sheets, page[:2000]
    for sheet in sheets:
        assert_encodings(f"{KEYCLOAK}{sheet}", 200, themed)
