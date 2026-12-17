"""The spike's checks (#195), run by run.sh in tools/browser's image, inside
the spike's network, one phase at a time (-k test_<phase>_). Environment:
SITE (http://namuroh.test:8080), PAGES (http://pages:8080), RENDER
(http://render:8080), OLD_ASSET (phases b and c: v1's script)."""

import os
import re
from html.parser import HTMLParser

import pytest
from playwright.sync_api import APIRequestContext, Browser, Page, sync_playwright

SITE = os.environ["SITE"]
PAGES = os.environ["PAGES"]
RENDER = os.environ["RENDER"]
SCRIPT = re.compile(r'<script type="module" crossorigin src="(/assets/[^"]+\.js)"')

CV = {
    "title": "CV",
    "description": "Research & engineering, 2020–2026.",
    "markdown": """Researcher and engineer.

## Experience

- **The lab**, 2020–2026: [a link](https://example.com) and `code`
- Raw HTML stays text: <script>alert(1)</script>
- A bad link stays text: [click](javascript:alert(1))

```demo
quakes
```
""",
}
ABOUT = {"title": "About", "description": "Who runs this site.", "markdown": "About *this* site.\n\n1. one\n2. two\n"}

# Records every #page node the DOM loses, from the document's first byte.
# Hydration keeps the pre-rendered nodes; a fresh render replaces them.
WATCH_PAGE = """
window.__pageRemoved = 0;
new MutationObserver((records) => {
  for (const r of records) for (const n of r.removedNodes)
    if (n.nodeType === 1 && (n.id === "page" || n.querySelector?.("#page"))) window.__pageRemoved++;
}).observe(document, { childList: true, subtree: true });
"""


@pytest.fixture(scope="module")
def pw():
    with sync_playwright() as p:
        yield p


@pytest.fixture(scope="module")
def browser(pw):
    b = pw.chromium.launch()
    yield b
    b.close()


@pytest.fixture(scope="module")
def api(pw) -> APIRequestContext:
    c = pw.request.new_context()
    yield c
    c.dispose()


class Meta(HTMLParser):
    """What a link-preview bot reads: the title, meta tags and links."""

    def __init__(self, html: str):
        super().__init__()
        self.title, self.meta, self.links, self._in_title = "", {}, {}, False
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "title":
            self._in_title = True
        elif tag == "meta" and ("property" in a or "name" in a):
            self.meta[a.get("property") or a["name"]] = a["content"]
        elif tag == "link":
            self.links[a["rel"]] = a["href"]

    def handle_endtag(self, tag):
        self._in_title = self._in_title and tag != "title"

    def handle_data(self, data):
        if self._in_title:
            self.title += data


def watch_errors(page: Page) -> list[str]:
    """Console errors, CSP violations among them, and uncaught exceptions."""
    errors: list[str] = []
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.on("pageerror", lambda e: errors.append(str(e)))
    return errors


def publish(api: APIRequestContext, slug: str, page: dict):
    return api.put(f"{PAGES}/pages/{slug}", data=page)


def open_hydrated(browser: Browser, path: str):
    """Loads a page with scripts on; returns the context, page, errors and
    every asset response, once the app has taken over (its effects ran)."""
    ctx = browser.new_context()
    ctx.add_init_script(WATCH_PAGE)
    page = ctx.new_page()
    errors = watch_errors(page)
    assets, calls = [], []
    page.on("response", lambda r: assets.append(r) if "/assets/" in r.url else None)
    page.on("request", lambda q: calls.append(q.url) if q.resource_type == "fetch" else None)
    r = page.goto(f"{SITE}{path}")
    assert r.status == 200, r.status
    page.wait_for_selector(".demo-mounted", timeout=5000)
    # The page's data came in the file: the first render fetched nothing.
    assert calls == [], calls
    return ctx, page, errors, assets


# Phase a: release v1, app and renderer.


def test_a_publish(api):
    for slug, p in (("cv", CV), ("about", ABOUT), ("temp", ABOUT)):
        r = publish(api, slug, p)
        assert r.status == 200 and r.json() == {"slug": slug, "rendered": True}, (r.status, r.text())


def test_a_preview_without_javascript(api):
    """What LinkedIn's bot reads: no script run, the page's own title,
    description and Open Graph tags, and its content."""
    r = api.get(f"{SITE}/cv", headers={"User-Agent": "LinkedInBot/1.0 (compatible; Mozilla/5.0)"})
    assert r.status == 200, r.status
    assert r.headers["content-type"].startswith("text/html") and r.headers["cache-control"] == "no-cache", r.headers
    html = r.text()
    m = Meta(html)
    assert m.title == "CV · namuroh", m.title
    assert m.meta["description"] == CV["description"], m.meta
    assert m.meta["og:title"] == "CV" and m.meta["og:description"] == CV["description"], m.meta
    assert m.meta["og:type"] == "article" and m.meta["og:url"] == "https://namuroh.test/cv", m.meta
    assert m.links["canonical"] == "https://namuroh.test/cv", m.links
    assert "<h1>CV</h1>" in html and "Researcher and engineer." in html
    assert '<strong>The lab</strong>' in html and '<a href="https://example.com">a link</a>' in html
    # Raw HTML and a javascript: link render as text, never as markup.
    assert "<script>alert" not in html and "&lt;script>alert(1)&lt;/script>" in html, html
    assert 'href="javascript' not in html
    # The demonstration's slot: empty, with a loading indicator.
    assert '<div class="demo" data-demo="quakes"><p class="loading">Loading quakes…</p></div>' in html
    # The page's data, for hydration, as JSON the CSP allows.
    assert '<script type="application/json" id="page-data">{"slug":"cv",' in html
    assert "\\u003cscript>alert(1)\\u003c/script>" in html


def test_a_hydrates_in_place(browser):
    """With scripts on, the app hydrates the file from its embedded data, with
    no fetch: the article is never replaced, the slot's component mounts, no
    console or CSP error."""
    ctx, page, errors, assets = open_hydrated(browser, "/cv")
    assert page.evaluate("window.__pageRemoved") == 0, "the pre-rendered page was replaced"
    assert page.inner_text("#page h1") == "CV" and page.title() == "CV · namuroh"
    assert page.inner_text("#release") == "release v1"
    assert assets and all(a.status == 200 for a in assets), [(a.url, a.status) for a in assets]
    assert errors == [], errors
    ctx.close()


def test_a_move_in_app_renders_the_same(browser):
    """An in-app move fetches the page's Markdown and renders it with the same
    components: the result matches the pre-rendered file's, element for
    element, and no document is requested."""
    ctx = browser.new_context(java_script_enabled=False)
    p = ctx.new_page()
    p.goto(f"{SITE}/about")
    prerendered = p.inner_html("#page")
    ctx.close()

    ctx, page, errors, _ = open_hydrated(browser, "/cv")
    requests = []
    page.on("request", lambda q: requests.append((q.resource_type, q.url)))
    page.click("#to-about")
    page.wait_for_url(f"{SITE}/about")
    page.wait_for_selector("#page h1:text('About')")
    assert page.inner_html("#page") == prerendered
    assert page.title() == "About · namuroh"
    assert [u for t, u in requests if t == "document"] == [], requests
    assert ("fetch", f"{SITE}/api/pages/pages/about") in requests, requests
    assert errors == [], errors
    ctx.close()


def test_a_trailing_slash_redirects(api):
    for path, to in (("/cv/", "/cv"), ("/cv/?ref=x", "/cv?ref=x")):
        r = api.get(f"{SITE}{path}", max_redirects=0)
        assert r.status == 308 and r.headers["location"] == to, (path, r.status, r.headers)


def test_a_reserved_slug_refused(api):
    """The pages service refuses the app's routes, the gateway's paths and the
    app's server's own; the renderer refuses them too."""
    for slug in ("admin", "quakes", "login", "api", "assets", "Bad_Slug", "a--b"):
        r = publish(api, slug, ABOUT)
        assert r.status == 400, (slug, r.status, r.text())
    assert api.post(f"{RENDER}/render/admin").status == 422
    assert api.post(f"{RENDER}/render/quakes").status == 422
    # The app's own route is untouched.
    assert Meta(api.get(f"{SITE}/quakes").text()).title == "Quake watch · namuroh"


def test_a_demonstration_shell(api):
    """A demonstration's route, pre-rendered at build: title, description,
    notice and a loading indicator."""
    r = api.get(f"{SITE}/quakes")
    html = r.text()
    assert r.status == 200 and Meta(html).meta["og:description"] == "Recent earthquakes, from USGS's public feed."
    assert '<p class="notice">For demonstration and entertainment purposes only.</p>' in html
    assert '<p class="loading">Loading quakes…</p>' in html


def test_a_deleted_page_is_a_real_404(api, browser):
    assert api.get(f"{SITE}/temp").status == 200
    r = api.delete(f"{PAGES}/pages/temp")
    assert r.status == 200 and r.json()["rendered"] is True, r.text()
    r = api.get(f"{SITE}/temp")
    assert r.status == 404 and '<h1 id="not-found">Not found</h1>' in r.text(), r.status
    ctx = browser.new_context()
    page = ctx.new_page()
    assert page.goto(f"{SITE}/temp").status == 404
    page.wait_for_selector("#not-found")
    ctx.close()


def test_a_volume_is_not_an_address(api):
    for path in ("/_published/pages/cv.html", "/_published/assets/x.js", "/404.html", "/_shell.html"):
        assert api.get(f"{SITE}{path}").status == 404, path


# Phase stale: run.sh has copied cv.html to stale.html on the volume.


def test_stale_file_removed_by_rebuild(api):
    assert api.get(f"{SITE}/stale").status == 200
    assert api.post(f"{RENDER}/rebuild").status == 200
    assert api.get(f"{SITE}/stale").status == 404
    assert api.get(f"{SITE}/cv").status == 200


# Phase down: run.sh has stopped the renderer.


def test_down_publish_saves_without_rendering(api):
    """A failed render never fails the save: the page is published, and the
    answer says its file isn't written yet."""
    r = publish(api, "late", ABOUT)
    assert r.status == 200 and r.json() == {"slug": "late", "rendered": False}, r.text()
    assert api.get(f"{PAGES}/pages/late").status == 200
    assert api.get(f"{SITE}/late").status == 404
    # Pages already rendered keep being served.
    assert api.get(f"{SITE}/cv").status == 200


# Phase up: run.sh has started the renderer again.


def test_up_start_repairs(api):
    r = api.get(f"{SITE}/late")
    assert r.status == 200 and Meta(r.text()).title == "About · namuroh", r.status


# Phase b: the app's server is release v2; the renderer is still v1, so the
# files on the volume name v1's script, which the v2 image doesn't have.


def test_b_old_files_still_work(api, browser):
    old = os.environ["OLD_ASSET"]
    new = SCRIPT.search(api.get(f"{SITE}/").text()).group(1)
    assert new != old, "the release didn't change the script"
    assert SCRIPT.search(api.get(f"{SITE}/cv").text()).group(1) == old
    ctx, page, errors, assets = open_hydrated(browser, "/cv")
    assert page.evaluate("window.__pageRemoved") == 0
    assert page.inner_text("#release") == "release v1"
    assert [(a.url, a.status) for a in assets] == [(f"{SITE}{old}", 200)]
    assert errors == [], errors
    ctx.close()


# Phase c: the renderer is release v2 too, and has re-rendered at its start.


def test_c_rerendered_on_deploy(api, browser):
    old = os.environ["OLD_ASSET"]
    new = SCRIPT.search(api.get(f"{SITE}/").text()).group(1)
    assert SCRIPT.search(api.get(f"{SITE}/cv").text()).group(1) == new != old
    ctx, page, errors, _ = open_hydrated(browser, "/cv")
    assert page.evaluate("window.__pageRemoved") == 0
    assert page.inner_text("#release") == "release v2"
    assert errors == [], errors
    ctx.close()
    # v1's script is kept, for any page still open on it.
    assert api.get(f"{SITE}{old}").status == 200
