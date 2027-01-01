"""The lottery calculator's screen, /lottery (ADR 0026), signed out: its
pre-rendered file with the notice and the worked example, the choices and
their requests, other income's absence from everywhere but the requests, and
the states. The jackpot it starts at is test_lottery_start.py's, and the cards
above it test_lottery_cards.py's. Run by test.sh with test_app.py's first part.
Environment: as test_browser.py's, and EXAMPLE, the app's example.json;
PRIVATE, a number test.sh then looks for in every service's log; STATE_DIR,
where the live answers are left as example.json (test.sh's EXAMPLE_OUT).
"""

import json
import math
import os
import re
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from playwright.sync_api import Browser, Page, Route, expect
from test_app import SITE, browser, unexpected, watch_errors  # noqa: F401 (browser is a fixture)

pytestmark = pytest.mark.before_restart

API = f"{SITE}/api/lottery/games"
CURRENT = f"{SITE}/api/lottery/current"
# The worked example's address: /lottery itself starts at the current jackpot.
BILLION = f"{SITE}/lottery?jackpot=1000000000"
CURVE = "min_jackpot=60000000&max_jackpot=2040000000&points=100"
# The example's parts, and the default choices' request for each.
REQUESTS = {
    "rules": "/powerball",
    "value": "/powerball/value?jackpot=1000000000",
    "curve": f"/powerball/curve?{CURVE}",
    "alone": f"/powerball/curve?{CURVE}&tickets=0",
    "payout": "/powerball/payout?jackpot=1000000000",
}

# ADR 0025, section 7, and ADR 0026, section 5: decided word for word, so
# they're written out here again, not read from the app.
NOTICE = "For entertainment, educational and demonstration purposes only. This is not financial advice."
HELPLINE = (
    "If gambling is a problem for you or someone you know, free and confidential help is available: call "
    "1-800-GAMBLER, or text SUPPORT to 53342 (California's Office of Problem Gambling)."
)
INLINE_STYLE = re.compile(r"<[a-z][^>]*\sstyle=|<style[\s>]", re.I)
# Nothing waits: the numbers are live, the latest answer is in, and so is the
# cards'.
SETTLED = '#lottery[data-numbers="live"]:not(:has([aria-busy])):has(#lottery-status > .visually-hidden)'


@pytest.fixture(scope="module", autouse=True)
def both_games_in(browser: Browser):  # noqa: F811
    """The lottery's job reads the stand-in's jackpots as the service starts."""
    ctx = browser.new_context(ignore_https_errors=True)
    until = time.monotonic() + 30
    while len(ctx.request.get(CURRENT).json()["games"]) < 2:
        assert time.monotonic() < until, "the jackpots aren't in"
        time.sleep(0.5)
    ctx.close()


def visit(browser: Browser, **options) -> tuple[Page, list[str], list[str]]:
    """A new visitor's page, its errors, and the lottery's requests as sent,
    from /games on."""
    page = browser.new_context(ignore_https_errors=True, **options).new_page()
    asked: list[str] = []
    page.on("request", lambda r: asked.append(r.url.removeprefix(API)) if r.url.startswith(API) else None)
    return page, watch_errors(page), asked


def back(page: Page) -> str:
    return page.inner_text("#lottery-back")


def calculator(page: Page) -> list[str]:
    """Its text, without the cards', which say how long ago they were read."""
    return page.locator(".lottery-try, .lottery-main, .lottery-more, .assume").all_inner_texts()


def pick(page: Page, jackpot: str) -> None:
    """One of the jackpot buttons, by its whole name."""
    page.get_by_role("button", name=jackpot, exact=True).click()


def answer(page: Page, held: list[Route]) -> None:
    """Lets the requests a test held go on, then waits for their numbers."""
    while held:
        held.pop().continue_()
    page.wait_for_selector(SETTLED)


def kinds(asked: list[str]) -> list[str]:
    """Each request's route: "rules" is /games/{game} itself."""
    return sorted((urlsplit(a).path.split("/") + ["rules"])[2] for a in asked)


def same(a, b) -> bool:
    """Equal, but for the last digits of a float, which can differ from one
    kind of processor to another."""
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(map(same, a, b))
    if isinstance(a, float) or isinstance(b, float):
        return type(a) in (int, float) and type(b) in (int, float) and math.isclose(a, b, rel_tol=1e-9)
    return a == b


def test_example_is_the_live_answers(browser: Browser):  # noqa: F811
    """The worked example is the service's own answers for the default
    choices, so a new fit or rule that changes one fails here until
    example.json changes with it. The live answers are left in STATE_DIR in
    the file's own form: test.sh's EXAMPLE_OUT copies them out. A new tax
    year's answers change on January 1, with no pull request to change the
    example in, so an older example is compared with the answers for the last
    day of its own tax year (ADR 0026, section 6)."""
    ctx = browser.new_context(ignore_https_errors=True)

    def answers(on: str = "") -> dict:
        asked = {part: path + (f"{'&' if '?' in path else '?'}on={on}" if on else "") for part, path in REQUESTS.items()}
        return {part: ctx.request.get(f"{API}{path}").json() for part, path in asked.items()}

    live = answers()
    text = json.dumps(live, ensure_ascii=False, separators=(",", ":"))
    for close in ("}", "]"):  # a line for each part, and each point
        text = text.replace(f'{close},"', f'{close},\n"')
    Path(os.environ["STATE_DIR"], "example.json").write_text(text.replace("},{", "},\n{") + "\n")
    example = json.loads(Path(os.environ["EXAMPLE"]).read_text())
    if live["value"]["tax_year"] > (year := example["value"]["tax_year"]):
        live = answers(on=f"{year}-12-31")
    ctx.close()
    differ = [part for part in REQUESTS if not same(example.get(part), live[part])]
    assert example.keys() == live.keys() and differ == [], (
        f"example.json isn't the live answers: {differ}. If the change is meant, run tools/browser/test.sh with"
        " EXAMPLE_OUT=services/app/src/lottery/example.json, and look at what changed")


def test_with_scripts_off(browser: Browser):  # noqa: F811
    """ADR 0026, sections 1, 5 and 6: the file alone holds the point, the
    notice and the helpline word for word, and the example whole; the
    choices, which need scripts, are hidden."""
    page, _, asked = visit(browser, java_script_enabled=False)
    r = page.goto(f"{SITE}/lottery")
    assert r.status == 200, r.status
    match = INLINE_STYLE.search(r.text())
    assert match is None, match and match.group(0)
    assert page.title() == "Lottery calculator · namuroh"
    assert page.get_attribute('meta[name="description"]', "content")
    assert page.get_attribute("#nav-lottery", "aria-current") == "page"
    assert page.inner_text("h1") == "Why a lottery ticket loses money"
    notice = page.locator("#lottery-notice")
    assert notice.is_visible()
    said = [" ".join(p.split()) for p in notice.locator("p").all_text_contents()]
    assert said == [f"Notice {NOTICE}", HELPLINE], said
    assert page.get_attribute("#lottery-helpline a", "href") == "tel:+18004262537"
    assert page.inner_text("#lottery-helpline a") == "1-800-GAMBLER"
    assert page.is_visible("#lottery-noscript") and page.inner_text("#lottery-noscript") == (
        "The numbers below are a worked example, for a $1 billion jackpot. Changing them needs JavaScript, which is off.")
    # Nothing says it's today's, and nothing waits.
    assert page.inner_text("#lottery-start") == "What a dollar would give back at a jackpot you choose."
    assert page.inner_text("#answer-title") == "Powerball, at a $1 billion jackpot"
    # The cards need scripts: a line says so, and their placeholders, which
    # hold no number, don't show.
    assert page.inner_text("#now-noscript") == "Today's numbers need JavaScript, which is off. The example below doesn't."
    assert not re.search(r"\d", page.text_content("#lottery-now .cards"))
    assert back(page) == "60¢"
    for shown in ("#lottery-answer .dollar", "#lottery-plot svg", ".curve-table", ".tiers-table", ".payout-table", "#lottery-assume"):
        assert page.is_visible(shown), f"{shown} doesn't show with scripts off"
    label = page.get_attribute("#lottery-plot svg", "aria-label")
    assert "to 79¢ near $1.84 billion, then falls" in label and page.get_attribute("#lottery-plot svg", "role") == "img", label
    for hidden in ("#lottery-now .cards", "#lottery-now .source", "#lottery-form", "#lottery-error"):
        assert not page.is_visible(hidden), f"{hidden} shows with scripts off"
    assert [e.is_visible() for e in page.locator("#lottery section.is-waiting:not(#lottery-now)").all()] == [False] * 4
    # The notice above the numbers, and the cards' line above the example.
    order = page.eval_on_selector_all("#lottery-title, #lottery-notice, #lottery section", "els => els.filter(e => e.checkVisibility()).map(e => e.id)")
    assert order == ["lottery-title", "lottery-notice", "lottery-now", "lottery-answer", "lottery-curve",
                     "lottery-tiers", "lottery-payout", "lottery-assume"], order
    assert asked == []
    page.context.close()


def test_what_the_notice_leaves_out_stands_once(browser: Browser):  # noqa: F811
    """ADR 0025, section 7: the notice is short, and each fact it leaves out
    stands where it applies, with scripts off too, and nowhere else."""
    page, _, _ = visit(browser, java_script_enabled=False)
    page.goto(f"{SITE}/lottery")
    whole = " ".join(page.inner_text("#lottery").split())
    for place, fact in (
        ("#lottery-tiers caption", "In California, every prize but the jackpot comes from a pool, so it differs."),
        ("#lottery-assume", "2027's federal income tax only"),
        ("#lottery-assume", "California doesn't tax California Lottery prizes."),
        ("#lottery-assume li:last-child", "This site isn't affiliated with any lottery, and the lotteries' official rules and results control."),
    ):
        assert fact in " ".join(page.inner_text(place).split()), f"{place} doesn't say: {fact}"
        assert whole.count(fact) == 1, f"said {whole.count(fact)} times: {fact}"
    page.context.close()


def test_at_a_billion_the_example_is_the_answer(browser: Browser):  # noqa: F811
    """At $1 billion the example shows while the live numbers, its own, are on
    their way. The app hydrates: the heading in the file is never replaced. One
    round of five requests, and the live region says the answer once."""
    page, errors, asked = visit(browser)
    page.add_init_script("""new MutationObserver((records) => {
        for (const r of records) for (const n of r.removedNodes)
          if (n.nodeType === 1 && (n.id === "lottery-title" || n.querySelector?.("#lottery-title"))) window.__replaced = true;
      }).observe(document, { childList: true, subtree: true });""")
    held: list[Route] = []
    page.route(f"{API}/**", held.append)
    page.goto(BILLION)
    page.wait_for_selector('#lottery[data-numbers="example"]')
    assert back(page) == "60¢" and page.text_content("#lottery-status") == ""
    page.wait_for_timeout(300)  # for a request too many
    assert len(held) == 5, asked
    answer(page, held)
    assert sorted(asked) == sorted(REQUESTS.values()), asked
    assert page.evaluate("window.__replaced") is None
    assert back(page) == "60¢" and page.url == BILLION
    assert page.text_content("#lottery-status") == "60 cents back for every $1 at a $1 billion Powerball jackpot; 14% chance of sharing."
    games = page.request.get(API).json()["games"]
    offered = page.eval_on_selector_all("#f-game > option", "els => els.map(e => [e.value, e.textContent])")
    assert sorted(offered) == sorted([g["game"], g["name"]] for g in games), offered
    assert page.is_enabled("#f-jackpot") and page.input_value("#f-jackpot") == "1,000"
    # The estimate, in the empty field and in words.
    assert page.get_attribute("#f-tickets", "placeholder") == "45"
    assert "between 34 and 63 million: 8 draws in 10" in page.inner_text("#lottery-tickets")
    assert "worth about the same today because" in page.inner_text("#lottery-tie")
    # The cards above the calculator; the choices between the answer and the
    # curve, for a phone and for the keyboard.
    order = page.eval_on_selector_all("#lottery-title, #lottery-notice, #lottery form, #lottery section", "els => els.map(e => e.id)")
    assert order == ["lottery-title", "lottery-notice", "lottery-now", "lottery-answer", "lottery-form", "lottery-curve",
                     "lottery-tiers", "lottery-payout", "lottery-assume"], order
    assert unexpected(errors, 401) == [], errors
    page.context.close()


def test_a_change_asks_only_for_what_it_touches(browser: Browser):  # noqa: F811
    """ADR 0026, section 7: a typed jackpot is one /value and one /payout,
    after a pause, and no /curve; and the other changes, as its table has
    them. The address follows, replacing its history entry."""
    page, errors, asked = visit(browser)
    page.goto(BILLION)
    page.wait_for_selector(SETTLED)
    entries = page.evaluate("history.length")

    def after(act, address: str) -> list[str]:
        asked.clear()
        act()
        page.wait_for_url(f"{SITE}{address}")
        page.wait_for_selector(SETTLED)
        page.wait_for_timeout(600)  # past the pause, for a request too many
        return kinds(asked)

    def typed() -> None:
        page.fill("#f-jackpot", "")
        page.locator("#f-jackpot").press_sequentially("2,000", delay=60)

    # Its 200 million on the way, in the pause between keys, asks nothing.
    assert after(typed, "/lottery?jackpot=2000000000") == ["payout", "value"], asked
    assert back(page) == "79¢" and "That's $2 billion." in page.inner_text("#h-jackpot")
    assert page.input_value("#f-jackpot") == "2,000"
    assert after(lambda: pick(page, "$500 million"), "/lottery?jackpot=500000000") == ["payout", "value"], asked
    pressed = page.eval_on_selector_all(".picks > [aria-pressed=true]", "els => els.map(e => e.textContent)")
    assert page.input_value("#f-jackpot") == "500" and pressed == ["$500 million"], pressed
    page.click("#lottery-more > summary")
    fill = lambda field, text: lambda: (page.fill(field, text), page.press(field, "Enter"))
    assert after(fill("#f-tickets", "12.5"), "/lottery?jackpot=500000000&tickets=12500000") == ["value"], asked
    assert after(fill("#f-cash", "210"), "/lottery?jackpot=500000000&tickets=12500000&cash=210000000") == ["payout", "value"], asked
    assert "% a year. If your money would earn more" in page.inner_text("#lottery-tie")
    assert after(lambda: page.select_option("#f-filing", "joint"),
                 "/lottery?jackpot=500000000&tickets=12500000&cash=210000000&filing=joint") == ["curve", "curve", "payout", "value"], asked
    assert page.text_content("label[for=f-option]") == "Add Power Play, $1 more a play"
    assert page.text_content("#h-option") == "Not sold in California."
    assert after(lambda: page.check("#f-option"),
                 "/lottery?jackpot=500000000&tickets=12500000&option=power-play&cash=210000000&filing=joint") == ["curve", "curve", "value"], asked
    # Another game drops the option, which it doesn't have.
    assert after(lambda: page.select_option("#f-game", "mega-millions"),
                 "/lottery?game=mega-millions&jackpot=500000000&tickets=12500000&cash=210000000&filing=joint") == ["curve", "curve", "payout", "rules", "value"], asked
    assert page.locator("#f-option").count() == 0 and "Mega Ball" in page.inner_text(".tiers-table")
    assert page.evaluate("history.length") == entries, "a change added a history entry"
    # A direct visit to that address gives the same page.
    shown = calculator(page)
    page.reload()
    page.wait_for_selector(SETTLED)
    page.click("#lottery-more > summary")
    assert calculator(page) == shown
    assert [page.input_value(f) for f in ("#f-jackpot", "#f-tickets", "#f-cash", "#f-filing")] == ["500", "12.5", "210", "joint"]
    assert unexpected(errors, 401) == [], errors
    page.context.close()


def test_a_refused_number_asks_for_nothing(browser: Browser):  # noqa: F811
    """What's typed is parsed, never passed on: refused under its field, tied
    to it, with the numbers and the address as they were, which here aren't
    the defaults: a refused number mustn't bring those back."""
    page, errors, asked = visit(browser)
    address = f"{SITE}/lottery?jackpot=500000000&tickets=12500000&cash=210000000"
    page.goto(address)
    page.wait_for_selector(SETTLED)
    page.click("#lottery-more > summary")
    asked.clear()
    before = back(page)
    for field, text, says in (("jackpot", "0.5", "Between 1 and 10,000 million."), ("jackpot", "1e3", "Type a number, such as 1,000 or 1.5."),
                              ("tickets", "-1", "Type a number"), ("cash", "501", "no more than the jackpot"),
                              ("income", "80,000.50", "Whole dollars only.")):
        was = page.input_value(f"#f-{field}")
        page.fill(f"#f-{field}", text)
        page.press(f"#f-{field}", "Enter")
        page.wait_for_selector(f"#p-{field}")
        assert says in page.inner_text(f"#p-{field}"), (field, page.inner_text(f"#p-{field}"))
        assert page.get_attribute(f"#f-{field}", "aria-invalid") == "true"
        assert f"p-{field}" in page.get_attribute(f"#f-{field}", "aria-describedby").split()
        page.wait_for_timeout(600)  # past the pause, for a request that shouldn't be
        assert asked == [] and page.url == address and back(page) == before, (field, text, asked, page.url)
        page.fill(f"#f-{field}", was)
        page.press(f"#f-{field}", "Enter")
        page.wait_for_selector(f"#p-{field}", state="detached")
    assert asked == [] and page.url == address, (asked, page.url)
    assert unexpected(errors, 401) == [], errors
    page.context.close()


def test_other_income_is_only_in_the_requests(browser: Browser):  # noqa: F811
    """ADR 0026, section 2: the other income goes to the calculator, with
    requests no cache keeps, and nowhere else: not the address, the history,
    the sign-in link, the title, the browser's storage or the page's text. An
    address that brings one is ignored and rewritten. test.sh looks for the
    same number in every service's log."""
    income = os.environ["PRIVATE"]
    page, errors, asked = visit(browser)
    sent = []
    page.on("request", lambda r: sent.append(r) if r.url.startswith(API) and f"income={income}" in r.url else None)
    # Every address the page gives itself, one it corrects at once included.
    page.add_init_script("""window.__addresses = [];
      for (const move of ["pushState", "replaceState"]) {
        const real = history[move];
        history[move] = function (state, title, url) { window.__addresses.push(`${JSON.stringify(state)} ${url}`); return real.apply(this, arguments); };
      }""")
    page.goto(f"{SITE}/lottery")
    page.wait_for_selector(SETTLED)
    page.click("#lottery-more > summary")
    plain = page.inner_text("#lottery-assume")
    asked.clear()
    page.fill("#f-income", income)
    page.press("#f-income", "Enter")
    expect(page.locator("#lottery-assume")).not_to_have_text(plain, use_inner_text=True)
    page.wait_for_selector(SETTLED)
    assert kinds(asked) == ["curve", "curve", "payout", "value"] and len(sent) == 4, asked
    for r in sent:  # what fetch's no-store sends: nothing read from the cache, and nothing written
        assert r.all_headers().get("cache-control") == "no-cache", r.all_headers()
    assert "on top of the other income you gave" in page.inner_text("#lottery-assume")

    def places() -> str:
        return json.dumps([page.url, page.title(), page.get_attribute("#sign-in", "href"), page.evaluate("""() => [ __addresses,
            JSON.stringify(history.state), document.cookie, JSON.stringify({ ...localStorage }), JSON.stringify({ ...sessionStorage }),
            document.documentElement.outerHTML, document.documentElement.innerText]""")])

    held = re.compile("|".join({income, f"{int(income):,}"}) + "|income=")
    assert not held.search(places()), held.search(places())
    # It stays out when another choice moves the address, and after a visit
    # elsewhere and back, by when it's gone.
    pick(page, "$2 billion")
    page.wait_for_url(f"{SITE}/lottery?jackpot=2000000000")
    page.wait_for_selector(SETTLED)
    assert len(sent) == 6 and not held.search(places())
    assert any("jackpot=2000000000" in a for a in page.evaluate("__addresses")), "the addresses weren't watched"
    assert page.get_attribute("#sign-in", "href") == "/login?return_to=%2Flottery%3Fjackpot%3D2000000000"
    page.click("#nav-quakes")
    page.wait_for_url(f"{SITE}/quakes")
    page.go_back()
    page.wait_for_url(f"{SITE}/lottery?jackpot=2000000000")
    page.wait_for_selector(SETTLED)
    assert len(sent) == 6 and page.input_value("#f-income") == "" and not held.search(places())
    # Brought by a link: ignored, and taken out, with the choices kept.
    page.goto(f"{SITE}/lottery?jackpot=1500000000&income={income}")
    page.wait_for_url(f"{SITE}/lottery?jackpot=1500000000")
    page.wait_for_selector(SETTLED)
    assert len(sent) == 6 and back(page) == "75¢" and page.input_value("#f-income") == ""
    assert not held.search(places())
    assert unexpected(errors, 401) == [], errors
    page.context.close()


def test_a_return_above_a_dollar_is_explained(browser: Browser):  # noqa: F811
    """ADR 0026, section 4: no one else playing at $2 billion gives back
    $1.12, which the page shows, with the choice that did it and what the
    estimate gives instead. And section 8's sentence under "What these
    numbers assume": at 3%, near $1.8 billion, slightly more than it costs."""
    page, errors, _ = visit(browser)
    page.goto(f"{SITE}/lottery?jackpot=2000000000&tickets=0")
    page.wait_for_selector(SETTLED)
    assert back(page) == "$1.12"
    assert "back, on average, for every $1 spent, after federal tax: more than it costs" in page.inner_text("#lottery-answer .back")
    why = page.inner_text("#lottery-why")
    assert why.startswith("That's with no one else playing. With the ") and why.endswith(" million other tickets we'd estimate, it's 79¢."), why
    # The curve is still the estimate's: its peak is under a dollar.
    assert "it peaks at 79¢" in page.inner_text("#lottery-curve figcaption")
    for rate, much in ((3, "$1.02"), (4, "89¢")):
        page.goto(f"{SITE}/lottery?jackpot=1840000000&rate={rate}")
        page.wait_for_selector(SETTLED)
        assert back(page) == much, (rate, back(page))
    assert "At about 3% or less, a play near $1.8 billion would give back slightly more" in page.inner_text("#lottery-assume")
    assert unexpected(errors, 401) == [], errors
    page.context.close()


def test_a_tax_year_that_is_over_is_said(browser: Browser):  # noqa: F811
    """ADR 0026, section 6: once the tax year is over by the server's clock,
    and until the next one's tax is entered, the assumptions say so. In UTC,
    as the service counts: it's still December 31 in this browser."""
    page, errors, _ = visit(browser, timezone_id="America/Los_Angeles")
    year = page.request.get(f"{API}{REQUESTS['value']}").json()["tax_year"]
    at = {"date": ""}
    page.route(f"{API}/**", lambda r: (a := r.fetch()) and r.fulfill(response=a, headers={**a.headers, **at}))
    for date, over in ((f"31 Dec {year} 23:59:59", 0), (f"01 Jan {year + 1} 00:00:00", 1)):
        at["date"] = f"Fri, {date} GMT"
        page.goto(f"{SITE}/lottery")
        page.wait_for_selector(SETTLED)
        assert page.locator("#lottery-tax-over").count() == over, date
    assert page.inner_text("#lottery-tax-over").strip() == f"{year} is over, and {year + 1}'s tax isn't entered here yet."
    assert unexpected(errors, 401) == [], errors
    page.context.close()


def test_another_address_waits_with_no_numbers(browser: Browser):  # noqa: F811
    """ADR 0026, section 6: at an address with other choices, the example
    gives way to placeholders until the answers come, so no number stands
    under another's jackpot. After 5 s the page says the calculator is slow.
    A change then keeps the last numbers, dimmed and busy, until the new."""
    page, errors, _ = visit(browser)
    held: list[Route] = []
    page.route(f"{API}/**", held.append)
    page.clock.install()
    page.goto(f"{SITE}/lottery?jackpot=2000000000")
    page.wait_for_selector('#lottery[data-numbers="none"]')
    expect(page.locator("#f-jackpot")).to_have_value("2,000")
    assert page.locator("#lottery-back, #lottery .numbers, #lottery-assume").count() == 0
    assert page.locator(":is(.lottery-main, .lottery-more) > section[aria-busy=true]").count() == 4
    assert "slow" not in page.inner_text("#lottery-status")
    page.clock.run_for(5_100)
    page.wait_for_selector("text=The calculator is slow to answer…")
    answer(page, held)
    assert back(page) == "79¢" and "slow" not in page.inner_text("#lottery-status")
    pick(page, "$500 million")
    page.wait_for_selector("#lottery-answer[aria-busy=true]")
    assert back(page) == "79¢" and "$2 billion jackpot" in page.inner_text("#answer-title")
    # It fades, so this waits. (expect, not wait_for_function: the app's CSP
    # refuses eval.)
    expect(page.locator("#lottery-answer")).to_have_css("opacity", "0.45")
    assert page.text_content("#lottery-status") == ""
    answer(page, held)
    assert back(page) == "38¢"
    assert unexpected(errors, 401) == [], errors
    page.context.close()


def test_a_newer_change_drops_the_older(browser: Browser):  # noqa: F811
    """ADR 0026, section 7: a change made while another's answers are awaited
    aborts its requests, so a late answer can't put back the older numbers."""
    page, errors, _ = visit(browser)
    aborted: list[str] = []
    page.on("requestfailed", lambda r: aborted.append(f"{r.url.removeprefix(API)} {r.failure}"))
    page.goto(BILLION)
    page.wait_for_selector(SETTLED)
    held: list[Route] = []
    older = lambda url: url.startswith(API) and "jackpot=500000000" in url
    page.route(older, held.append)
    pick(page, "$500 million")
    page.wait_for_selector("#lottery-answer[aria-busy=true]")
    pick(page, "$2 billion")
    page.wait_for_selector(SETTLED)
    assert back(page) == "79¢"
    assert sorted(aborted) == ["/powerball/payout?jackpot=500000000 net::ERR_ABORTED",
                               "/powerball/value?jackpot=500000000 net::ERR_ABORTED"], aborted
    assert len(held) == 2 and unexpected(errors, 401) == [], errors
    page.context.close()


def test_the_calculator_down(browser: Browser):  # noqa: F811
    """ADR 0026, section 6: with the API blocked, the example stays, named as
    one, at any address; Try again recovers. Once numbers have come, a change
    that fails keeps them, and names the jackpot they're for."""
    page, errors, _ = visit(browser)
    down = lambda: page.route(f"{API}/**", lambda r: r.abort())
    up = lambda: page.unroute(f"{API}/**")
    for address, shows in ((f"{SITE}/lottery", "25¢"), (BILLION, "60¢"), (f"{SITE}/lottery?game=mega-millions&jackpot=2000000000", "56¢")):
        down()
        page.goto(address)
        page.wait_for_selector("#lottery-error[role=alert]")
        said = page.inner_text("#lottery-error")
        assert "didn't answer" in said and "a worked example: Powerball at a $1 billion jackpot" in said, said
        assert page.get_attribute("#lottery", "data-numbers") == "example" and back(page) == "60¢"
        up()
        page.click("#lottery-retry")
        page.wait_for_selector(SETTLED)
        assert page.locator("#lottery-error").count() == 0 and back(page) == shows, back(page)

    page.goto(BILLION)
    page.wait_for_selector(SETTLED)
    # One of the two answers alone isn't enough: numbers from two choices
    # never stand together.
    page.route(f"{API}/powerball/payout**", lambda r: r.fulfill(status=503, body='{"error": "x"}'))
    pick(page, "$2 billion")
    page.wait_for_selector("#lottery-error")
    said = page.inner_text("#lottery-error")
    assert "(503)" in said and "still the numbers for Powerball at a $1 billion jackpot" in said, said
    assert back(page) == "60¢" and page.get_attribute("#lottery", "data-numbers") == "live"
    assert page.locator("#lottery [aria-busy]").count() == 0, "dimmed for good"
    page.unroute(f"{API}/powerball/payout**")
    page.click("#lottery-retry")
    page.wait_for_selector(SETTLED)
    assert back(page) == "79¢"
    assert unexpected(errors, 401, 503) == [e for e in errors if "net::ERR_FAILED" in e], errors
    page.context.close()


def test_an_answer_that_isnt_json(browser: Browser):  # noqa: F811
    """A page where an answer should be, as a proxy in between might send, is a
    failure like any other: the example stays, and Try again recovers."""
    page, errors, _ = visit(browser)
    page.route(f"{API}/powerball/value**", lambda r: r.fulfill(body="<!doctype html>"))
    page.goto(f"{SITE}/lottery")
    page.wait_for_selector("#lottery-error")
    assert "sent an answer this page can't use" in page.inner_text("#lottery-error")
    assert page.get_attribute("#lottery", "data-numbers") == "example"
    page.unroute(f"{API}/powerball/value**")
    page.click("#lottery-retry")
    page.wait_for_selector(SETTLED)
    assert unexpected(errors, 401) == [], errors
    page.context.close()


def test_an_address_with_values_that_arent_choices(browser: Browser):  # noqa: F811
    """Each falls back to its default, which for the jackpot is the game's
    current one, and the live region names it, an income in the same link or
    not."""
    page, errors, _ = visit(browser)
    for income in ("", "&income=1"):
        page.goto(f"{SITE}/lottery?game=mega-millions&jackpot=1e9&rate=99{income}")
        page.wait_for_selector(SETTLED)
        assert "The link's jackpot and interest rate aren't choices here, so the defaults are used." in page.inner_text("#lottery-status")
        assert back(page) == "22¢" and page.input_value("#f-game") == "mega-millions" and page.input_value("#f-jackpot") == "87"
        assert "income" not in page.url
    pick(page, "$2 billion")
    page.wait_for_url(f"{SITE}/lottery?game=mega-millions&jackpot=2000000000")
    page.wait_for_selector(SETTLED)
    assert page.inner_text("#lottery-status").strip() != "" and "The link's" not in page.inner_text("#lottery-status")
    assert unexpected(errors, 401) == [], errors
    page.context.close()


def test_the_curves_pointer(browser: Browser):  # noqa: F811
    """A pointer moves the dots and the readout to the nearest point, and
    they return to the chosen jackpot after it; a tap's stay until the next
    tap elsewhere. The live region says none of it. A jackpot off the curve
    has no dot, and a line says why."""
    page, errors, _ = visit(browser, has_touch=True)
    page.goto(BILLION)
    page.wait_for_selector(SETTLED)
    readout = lambda: page.inner_text("#lottery-readout")
    chosen = "At $1 billion: 60¢ back with other people playing, 63¢ if no one else played."
    pointed = "At $2 billion: 79¢ back with other people playing, $1.12 if no one else played."
    assert readout() == chosen and page.locator(".plot .dot").count() == 2
    dots = lambda: page.eval_on_selector_all(".plot .dot", "els => els.map(e => e.getAttribute('d'))")
    before, status = dots(), page.text_content("#lottery-status")
    box = page.locator("#lottery-plot").bounding_box()
    at = {"x": box["width"] * 2000 / 2040, "y": 40}
    page.hover("#lottery-plot", position=at)
    assert readout() == pointed and dots() != before
    page.mouse.move(2, 2)
    assert readout() == chosen and dots() == before
    page.tap("#lottery-plot", position=at)
    assert readout() == pointed
    page.tap("h1")
    assert readout() == chosen and page.text_content("#lottery-status") == status
    page.fill("#f-jackpot", "5,000")
    page.press("#f-jackpot", "Enter")
    page.wait_for_url(f"{SITE}/lottery?jackpot=5000000000")
    page.wait_for_selector(SETTLED)
    assert "no jackpot has been that large" in readout() and page.locator(".plot .dot").count() == 0
    assert unexpected(errors, 401) == [], errors
    page.context.close()


def test_keyboard_and_sizes(browser: Browser):  # noqa: F811
    """ADR 0026, section 9: the keyboard's order is the page's, the cards'
    links before the calculator, and what's pressed is at least 44 px high."""
    page, errors, _ = visit(browser, viewport={"width": 390, "height": 844})
    page.goto(f"{SITE}/lottery")
    page.wait_for_selector(SETTLED)
    page.click("#lottery-more > summary")
    page.focus("#lottery-helpline a")
    order = []
    for _ in range(17):
        page.keyboard.press("Tab")
        order.append(page.evaluate("() => { const e = document.activeElement; return e.id || e.parentElement.id || e.textContent; }"))
    assert order == ["Try it in the calculator with the Powerball jackpot", "Try it in the calculator with the Mega Millions jackpot",
                     "f-game", "f-jackpot", "lottery-pick-now", "$500 million", "$1 billion", "$1.5 billion", "$2 billion", "lottery-more",
                     "f-tickets", "f-cash", "f-rate", "f-filing", "f-income", "f-option", "lottery-payments"], order
    small = page.eval_on_selector_all(
        "#lottery :is(button, input:not([type=checkbox]), select, summary, .to-calculator)",
        "els => els.map(e => [e.id || e.textContent, e.getBoundingClientRect().height]).filter(([, h]) => h < 44)")
    assert small == [], small
    assert unexpected(errors, 401) == [], errors
    page.context.close()


# What a phone must not do: scroll sideways, break an amount or the
# helpline's number across lines, or let a cell's text out of its cell.
LAYOUT = """() => {
    const lines = (e) => { const r = document.createRange(); r.selectNodeContents(e);
        return new Set([...r.getClientRects()].map((b) => Math.round(b.bottom / 4))).size; };
    const text = (e) => e.textContent;
    const cells = [...document.querySelectorAll("#lottery .numbers :is(td, tbody th)")].filter((e) => !e.closest(".words, .payout-table th"));
    const width = document.documentElement.clientWidth;
    return {
        scrolls: document.documentElement.scrollWidth - width,
        past: [...document.querySelectorAll("#lottery *, .site-header *")].filter((e) => e.checkVisibility() && !e.closest(".visually-hidden, .plot-x")
            && e.getBoundingClientRect().right > width + 1).map((e) => e.outerHTML.slice(0, 80)),
        broken: [...cells, document.querySelector("#lottery-helpline a")].filter((e) => lines(e) > 1).map(text),
        tight: cells.filter((e) => e.scrollWidth > e.clientWidth + 1).map(text),
    };
}"""


@pytest.mark.parametrize("width", [320, 390, 1280])
def test_reflow(browser: Browser, width: int):  # noqa: F811
    """ADR 0026, section 9: no sideways scroll, everything open, with small
    and large numbers, in both games. The $1 line's label sits at the line."""
    page, errors, _ = visit(browser, viewport={"width": width, "height": 844})
    for address in ("", "?jackpot=10000000000&tickets=2000000000&rate=2&option=power-play&filing=joint",
                    "?game=mega-millions&jackpot=1234567890&cash=512345678", "?jackpot=1000000"):
        page.goto(f"{SITE}/lottery{address}")
        page.wait_for_selector(SETTLED)
        page.click("#lottery-more > summary")
        page.click("#lottery-payments > summary")
        found = page.evaluate(LAYOUT)
        assert found == {"scrolls": 0, "past": [], "broken": [], "tight": []}, (address, found)
        label, line = [page.evaluate("(s) => document.querySelector(s).getBoundingClientRect().bottom", s)
                       for s in (".plot-even > span:not(:empty)", ".plot .even")]
        assert 0 <= line - label < 8, (address, label, line)
    assert unexpected(errors, 401) == [], errors
    page.context.close()


def test_sets_no_style_attribute(browser: Browser):  # noqa: F811
    """ADR 0023: nor in the page the app makes of the file, in any state."""
    page, errors, _ = visit(browser)
    styled = lambda: page.evaluate("() => [...document.querySelectorAll('[style], style')].map(e => e.outerHTML.slice(0, 120))")
    page.goto(f"{SITE}/lottery")
    page.wait_for_selector(SETTLED)
    page.hover("#lottery-plot")
    assert styled() == []
    page.click("#lottery-more > summary")
    page.click("#lottery-payments > summary")
    page.fill("#f-tickets", "x")
    page.press("#f-tickets", "Enter")
    page.wait_for_selector("#p-tickets")
    page.route(f"{API}/**", lambda r: r.abort())
    pick(page, "$2 billion")
    page.wait_for_selector("#lottery-error")
    assert styled() == []
    assert unexpected(errors, 401) == [e for e in errors if "net::ERR_FAILED" in e], errors
    page.context.close()
