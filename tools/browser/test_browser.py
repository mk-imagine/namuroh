"""The browser test (#34): a real browser signs in through the gateway, uses
whoami, and signs out. Run by test.sh in two parts around a restart of the
gateway and Redis: `-m before_restart`, then `-m after_restart`.

Environment: GATEWAY (https://namuroh.test), KEYCLOAK (https://auth.namuroh.test),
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

import pytest
from playwright.sync_api import Browser, BrowserContext, Page, sync_playwright

GATEWAY = os.environ["GATEWAY"]
KEYCLOAK = os.environ["KEYCLOAK"]
KEYCLOAK_DIRECT = os.environ["KEYCLOAK_DIRECT"]
PASSWORD = os.environ["KC_LOCAL_TEST_PASSWORD"]
STATE = Path(os.environ["STATE_DIR"])
ALICE = STATE / "alice.json"
UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


def sign_in(page: Page, username: str, path: str = "/whoami/me") -> None:
    """Opens a gateway path while signed out: the gateway sends the browser
    to Keycloak, which shows its form, then back to the path."""
    page.goto(f"{GATEWAY}{path}")
    assert page.url.startswith(f"{KEYCLOAK}/realms/namuroh/"), f"not at Keycloak's form: {page.url}"
    page.fill("#username", username)
    page.fill("#password", PASSWORD)
    page.click("#kc-login")
    page.wait_for_url(f"{GATEWAY}{path}")


def body_json(page: Page):
    return json.loads(page.inner_text("body"))


def fetch(page: Page, path: str, method: str = "GET", body=None) -> dict:
    """fetch() from the page, as the site's own scripts would: same origin,
    with the cookie, and no redirects followed."""
    return page.evaluate(
        """async ([url, method, body]) => {
            const opts = { method, redirect: "manual", headers: {} };
            if (body !== null) { opts.body = JSON.stringify(body); opts.headers["Content-Type"] = "application/json"; }
            const r = await fetch(url, opts);
            const text = r.type === "opaqueredirect" ? "" : await r.text();
            return { status: r.status, type: r.type, contentType: r.headers.get("content-type"), text };
        }""",
        [f"{GATEWAY}{path}", method, body],
    )


def at_keycloak_form(page: Page) -> bool:
    return page.url.startswith(f"{KEYCLOAK}/realms/namuroh/") and page.locator("#password").count() == 1


# --- Before the restart --------------------------------------------------------


@pytest.mark.before_restart
def test_https_only(browser: Browser):
    """Caddy (#35): plain HTTP and www redirect to the HTTPS name, and every
    answer carries HSTS."""
    ctx = browser.new_context(ignore_https_errors=True)
    host = GATEWAY.removeprefix("https://")
    for start in (f"http://{host}/whoami/me", f"https://www.{host}/whoami/me"):
        r = ctx.request.get(start, max_redirects=0)
        assert r.status in (301, 308), (start, r.status)
        assert r.headers["location"] == f"{GATEWAY}/whoami/me", (start, r.headers["location"])
    r = ctx.request.get(f"{GATEWAY}/login", max_redirects=0)
    assert r.headers.get("strict-transport-security", "").startswith("max-age="), r.headers
    r = ctx.request.get(f"{KEYCLOAK}/realms/namuroh/.well-known/openid-configuration")
    assert r.ok and r.json()["issuer"] == f"{KEYCLOAK}/realms/namuroh", r.text()
    assert r.headers.get("strict-transport-security", "").startswith("max-age="), r.headers
    ctx.close()


@pytest.mark.before_restart
def test_sign_in_and_read(browser: Browser):
    ctx = browser.new_context(ignore_https_errors=True)
    page = ctx.new_page()
    sign_in(page, "alice")
    me = body_json(page)
    assert UUID.match(me["namuroh_uid"]), me
    assert me["groups"] == ["whoami"], me
    cookies = {c["name"]: c for c in ctx.cookies(GATEWAY)}
    # Over HTTPS: the __Host- prefix and Secure (#35).
    session = cookies["__Host-namuroh_session"]
    assert session["httpOnly"] and session["secure"] and session["sameSite"] == "Lax", session
    assert session["path"] == "/" and not session["domain"].startswith("."), session
    assert not any("token" in c["name"].lower() for c in ctx.cookies()), "a token reached the browser"
    STATE.mkdir(parents=True, exist_ok=True)
    (STATE / "alice-uid").write_text(me["namuroh_uid"])
    ctx.storage_state(path=ALICE)
    ctx.close()


@pytest.mark.before_restart
def test_write_and_read_a_note(browser: Browser):
    ctx = browser.new_context(ignore_https_errors=True, storage_state=ALICE)
    page = ctx.new_page()
    page.goto(f"{GATEWAY}/whoami/me")
    created = fetch(page, "/whoami/notes", "POST", {"text": "written from a browser"})
    assert created["status"] == 201, created
    note = json.loads(created["text"])
    listed = fetch(page, "/whoami/notes")
    assert listed["status"] == 200, listed
    assert json.loads(listed["text"])["notes"][0]["id"] == note["id"], listed
    ctx.close()


@pytest.mark.before_restart
def test_cross_site_writes_refused(browser: Browser):
    """A write needs Origin equal to the gateway's own (#31)."""
    ctx = browser.new_context(ignore_https_errors=True, storage_state=ALICE)
    for headers in ({"Origin": "http://evil.example"}, {}):
        r = ctx.request.post(f"{GATEWAY}/whoami/notes", data='{"text":"x"}',
                             headers={"Content-Type": "application/json", **headers}, max_redirects=0)
        assert r.status == 403, (headers, r.status, r.text())
    ctx.close()


@pytest.mark.before_restart
def test_outside_the_group(browser: Browser):
    """carol is in no group: she signs in, and whoami refuses her."""
    ctx = browser.new_context(ignore_https_errors=True)
    page = ctx.new_page()
    sign_in(page, "carol")
    assert body_json(page) == {"error": "not allowed"}
    ctx.close()


@pytest.mark.before_restart
def test_concurrent_refresh(browser: Browser):
    """Once the access token is about to expire, 20 requests at once all
    succeed: one refreshes the session, the others wait for it. With rotation
    on, a second refresh with the same token would end the session (#32)."""
    ctx = browser.new_context(ignore_https_errors=True, storage_state=ALICE)
    page = ctx.new_page()
    page.goto(f"{GATEWAY}/whoami/me")
    lifespan = int(os.environ["TOKEN_LIFESPAN"])
    time.sleep(max(lifespan - 30, 0) + 3)  # past the gateway's 30 s refresh margin
    # A distinct URL each, and no cache: Chromium's HTTP cache would otherwise
    # hold identical GETs back until the first one finishes, and nothing would
    # overlap.
    results = page.evaluate(
        """async (url) => Promise.all(Array.from({ length: 20 }, (_, i) =>
            fetch(`${url}?n=${i}`, { redirect: "manual", cache: "no-store" })
              .then(r => ({ status: r.status, type: r.type }))))""",
        f"{GATEWAY}/whoami/me",
    )
    assert all(r == {"status": 200, "type": "basic"} for r in results), results
    ctx.storage_state(path=ALICE)
    ctx.close()


# --- After the restart ---------------------------------------------------------


@pytest.mark.after_restart
def test_session_survives_restart(browser: Browser):
    """The gateway and Redis were restarted: alice is still signed in (#33)."""
    ctx = browser.new_context(ignore_https_errors=True, storage_state=ALICE)
    page = ctx.new_page()
    # The saved state holds Keycloak's cookie too, which would sign alice back
    # in without a password; so no request may reach Keycloak at all.
    to_keycloak = []
    page.on("request", lambda r: r.url.startswith(KEYCLOAK) and to_keycloak.append(r.url))
    page.goto(f"{GATEWAY}/whoami/me")
    assert page.url == f"{GATEWAY}/whoami/me", page.url
    assert not to_keycloak, f"the session was lost and remade through Keycloak: {to_keycloak}"
    assert body_json(page)["namuroh_uid"] == (STATE / "alice-uid").read_text()
    ctx.close()


@pytest.mark.after_restart
def test_sign_out(browser: Browser):
    """Signing out ends the gateway's session and Keycloak's: the next visit
    shows Keycloak's password form."""
    ctx = browser.new_context(ignore_https_errors=True, storage_state=ALICE)
    page = ctx.new_page()
    page.goto(f"{GATEWAY}/whoami/me")
    out = fetch(page, "/logout", "POST", None)
    assert out["status"] == 200, out
    page.goto(f"{GATEWAY}/whoami/me")
    assert at_keycloak_form(page), page.url
    ctx.close()


@pytest.mark.after_restart
def test_back_channel_logout(browser: Browser):
    """Ending alice's Keycloak sessions from Keycloak's admin API ends her
    gateway session too (#29)."""
    ctx = browser.new_context(ignore_https_errors=True)
    page = ctx.new_page()
    sign_in(page, "alice")
    admin = ctx.request.post(f"{KEYCLOAK_DIRECT}/realms/master/protocol/openid-connect/token", form={
        "grant_type": "password", "client_id": "admin-cli",
        "username": "bootstrap-admin", "password": os.environ["KC_BOOTSTRAP_ADMIN_PASSWORD"],
    }).json()["access_token"]
    auth = {"Authorization": f"Bearer {admin}"}
    uid = body_json(page)["namuroh_uid"]
    r = ctx.request.post(f"{KEYCLOAK_DIRECT}/admin/realms/namuroh/users/{uid}/logout", headers=auth)
    assert r.status == 204, (r.status, r.text())
    # Keycloak calls the gateway on its own schedule: wait until the gateway
    # sends a request to sign in, for up to 10 s.
    for _ in range(40):
        if fetch(page, "/whoami/me")["type"] == "opaqueredirect":
            break
        time.sleep(0.25)
    page.goto(f"{GATEWAY}/whoami/me")
    assert at_keycloak_form(page), f"still signed in at the gateway: {page.url}"
    ctx.close()


# --- A sign-in the gateway no longer knows (#155) --------------------------------
# Keycloak's form outlives the gateway's record of a started sign-in (the
# state, 10 minutes), so a slow sign-in, an old tab, or a form submitted twice
# reaches /callback with a state the gateway doesn't know. Each starts the
# sign-in again at /login; with a Keycloak session it finishes at once. These
# tests stay few in sign-ins: /login and /callback allow 20 a minute (#36).

CALLBACK = re.compile(re.escape(GATEWAY) + r"/callback\?")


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
    page.goto(f"{GATEWAY}/whoami/me")
    assert page.url == f"{GATEWAY}/whoami/me", page.url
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
    start = ctx.request.get(f"{GATEWAY}/login", max_redirects=0)
    assert start.status == 303, start.status
    forged = re.sub(r"([?&]state=)[^&]*", r"\1expired-state", start.headers["location"])
    page.goto(forged)
    assert at_keycloak_form(page), page.url
    page.fill("#username", "alice")
    page.fill("#password", PASSWORD)
    with page.expect_response(CALLBACK) as first:
        page.click("#kc-login")
    assert answer(first.value) == (303, "/login")
    page.wait_for_url(f"{GATEWAY}/")  # return_to is lost with the state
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
    page.goto(f"{GATEWAY}/whoami/me")
    assert at_keycloak_form(page), page.url
    action = page.get_attribute("#kc-form-login", "action")
    page.fill("#username", "alice")
    page.fill("#password", PASSWORD)
    page.click("#kc-login")
    page.wait_for_url(f"{GATEWAY}/whoami/me")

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
    page.wait_for_url(f"{GATEWAY}/")
    signed_in(page)
    ctx.close()
