"""The cards at the top of /lottery (ADR 0026, section 12), signed out: what a
ticket gives back at each game's current jackpot, from GET
/api/lottery/current, which the lottery's job reads from the stand-in
(tools/fixtures/lottery_feed.py); the link into the calculator; and every
state, by changing that answer on its way to the page. Run by test.sh with
test_lottery.py, whose calculator stands below the cards.
Environment: as test_browser.py's.
"""

import json
import math
import re
import time
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta, timezone

import pytest
from playwright.sync_api import Browser, Page, Route, expect
from test_app import unexpected
from test_lottery import API, LAYOUT, SETTLED, SITE, back, browser, visit  # noqa: F401 (browser is a fixture)

pytestmark = pytest.mark.before_restart

CURRENT = f"{SITE}/api/lottery/current"
Change = Callable[[dict], None]


@pytest.fixture(scope="module", autouse=True)
def both_games_in(browser: Browser):  # noqa: F811
    """The job reads the stand-in as the service starts."""
    ctx = browser.new_context(ignore_https_errors=True)
    until = time.monotonic() + 30
    while len(ctx.request.get(CURRENT).json()["games"]) < 2:
        assert time.monotonic() < until, "the jackpots aren't in"
        time.sleep(0.5)
    ctx.close()


def api(page: Page) -> dict[str, dict]:
    """The service's own answer, by game."""
    return {g["game"]: g for g in page.request.get(CURRENT).json()["games"]}


def iso(at: datetime) -> str:
    return at.strftime("%Y-%m-%dT%H:%M:%SZ")


def serve(page: Page, change: Change = lambda body: None) -> None:
    """Answers the cards' request with the service's own answer, changed."""
    page.unroute(CURRENT)
    page.route(CURRENT, lambda r: fulfill(r, change))


def fulfill(route: Route, change: Change = lambda body: None) -> None:
    answer = route.fetch()
    body = answer.json()
    change(body)
    route.fulfill(status=200, body=json.dumps(body), headers={"content-type": "application/json", "date": answer.headers["date"]})


def fail(route: Route) -> None:
    route.fulfill(status=503, body='{"error": "x"}', headers={"content-type": "application/json"})


# The states, as changes to the answer.
def no_games(body: dict) -> None:
    body["games"] = []


def one_game(body: dict) -> None:
    body["games"] = [g for g in body["games"] if g["game"] == "powerball"]


def read_ago(hours: float, *games: str) -> Change:
    def change(body: dict) -> None:
        for g in body["games"]:
            if not games or g["game"] in games:
                g["as_of"] = iso(datetime.now(UTC) - timedelta(hours=hours))
    return change


def sales_closed(body: dict) -> None:
    for g in body["games"]:
        g["closes_at"] = iso(datetime.now(UTC) - timedelta(hours=1))


def usd(dollars: float) -> str:
    return f"${math.floor(dollars * 100 + 0.5) / 100:.2f}"


def words(dollars: int) -> str:
    """Of the stand-in's amounts: "$38.5 million"."""
    return f"${dollars / 1e6:.1f}".removesuffix(".0") + " million"


def text(page: Page, selector: str) -> str:
    return " ".join(page.inner_text(selector).replace("\u202f", " ").split())


def card(game: str) -> str:
    return f'.card[data-game="{game}"]'


def top(page: Page, selector: str) -> float:
    return page.evaluate("(s) => document.querySelector(s).getBoundingClientRect().top", selector)


# Two timezones a day apart, neither with a summer time.
@pytest.mark.parametrize(("zone", "offset"), [("Pacific/Kiritimati", 14), ("Pacific/Pago_Pago", -11)])
def test_the_cards_say_what_the_api_says(browser: Browser, zone: str, offset: int):  # noqa: F811
    """Each game's number, parts, jackpot, draw and figure before tax are the
    answer's, in the calculator's order of games. The draw's date is the same
    day everywhere; when the jackpots were read is in the reader's own time."""
    page, errors, _ = visit(browser, timezone_id=zone)
    page.goto(f"{SITE}/lottery")
    page.wait_for_selector(SETTLED)
    games = api(page)
    assert page.eval_on_selector_all(".card", "els => els.map(e => e.dataset.game)") == ["powerball", "mega-millions"]
    for game, g in games.items():
        small, total = usd(g["small"]["after_tax"]), usd(g["total"]["after_tax"])
        jackpot = f"${round(float(total[1:]) - float(small[1:]), 2):.2f}"
        assert abs(float(jackpot[1:]) - g["jackpot_part"]["after_tax"]) < 0.011, g
        day = date.fromisoformat(g["draw_date"])
        said = [" ".join(line.split()) for line in page.inner_text(card(game)).splitlines() if line.strip()]
        assert said == [
            g["name"], total, f"back, on average, for a ${g['price']} ticket",
            f"Smaller prizes: {small}", f"The jackpot: {jackpot}",
            "Jackpot", f"{words(g['jackpot'])}, or {words(g['cash'])} in cash",
            "Next draw", f"{day:%A, %B} {day.day}",
            "Before tax", f"{usd(g['total']['before_tax'])} back",
            "Try it in the calculator", f"with the {g['name']} jackpot"], (game, said)
        # The bar: the parts of each $1 paid, in thousandths.
        parts = page.eval_on_selector_all(f"{card(game)} .dollar > rect", "els => els.map(e => Number(e.getAttribute('width')))")
        assert parts[:2] == [1000, round(g["small"]["per_dollar_after_tax"] * 1000)], parts
        assert abs(parts[2] + 5 - g["jackpot_part"]["per_dollar_after_tax"] * 1000) <= 0.5, parts
    read = datetime.fromisoformat(min(g["as_of"] for g in games.values())).astimezone(timezone(timedelta(hours=offset)))
    as_of = f"as of {read:%b} {read.day}, {read.hour % 12 or 12}:{read:%M %p}, your time ("
    assert text(page, ".as-of").startswith(f"The jackpots are the California Lottery's, {as_of}"), (text(page, ".as-of"), as_of)
    assert "outside California, which pays its own from a pool." in text(page, ".source")
    assert page.locator("#lottery-old, .card-closed").count() == 0
    # The calculator keeps its own start.
    assert back(page) == "60¢" and page.input_value("#f-jackpot") == "1,000"
    assert unexpected(errors, 401) == [], errors
    page.context.close()


def test_what_a_screen_reader_gets(browser: Browser):  # noqa: F811
    """The large number and its words are one sentence; the bar is hidden, and
    its parts are read from the list beside it; each link names its game. While
    the cards load, a word says so, and no placeholder is read."""
    page, errors, _ = visit(browser)
    held: list[Route] = []
    page.route(CURRENT, held.append)
    page.goto(f"{SITE}/lottery")
    page.wait_for_selector('#lottery[data-numbers="live"]')
    loading = page.locator("#lottery-now").aria_snapshot()
    assert "Loading…" in loading and "listitem" not in loading and "link" not in loading, loading
    fulfill(held.pop())
    page.wait_for_selector(SETTLED)
    for game, g in api(page).items():
        read = page.locator(card(game)).aria_snapshot()
        sentence = f"{usd(g['total']['after_tax'])} back, on average, for a ${g['price']} ticket"
        assert f'heading "{g["name"]}" [level=3]' in read and f"paragraph: {sentence}" in read, read
        assert f"Smaller prizes: {usd(g['small']['after_tax'])}" in read and "The jackpot: $" in read and "img" not in read, read
        assert f'link "Try it in the calculator with the {g["name"]} jackpot"' in read, read
    assert unexpected(errors, 401) == [], errors
    page.context.close()


@pytest.mark.parametrize("width", [320, 390, 768, 1280])
def test_nothing_moves_when_the_cards_arrive(browser: Browser, width: int):  # noqa: F811
    """The file's placeholders are the cards' size, whether sales are open or
    closed: each card lands on its own, and the calculator stays where it is."""
    for change in (lambda body: None, sales_closed):
        page, errors, _ = visit(browser, viewport={"width": width, "height": 900})
        held: list[Route] = []
        page.route(CURRENT, held.append)
        page.goto(f"{SITE}/lottery")
        page.wait_for_selector('#lottery[data-numbers="live"]')
        boxes = lambda: page.eval_on_selector_all(
            ".card, .source, .lottery-try, #lottery-form", "els => els.map(e => { const b = e.getBoundingClientRect(); return [b.x, b.y, b.width, b.height]; })")
        before = boxes()
        assert page.locator(".card[aria-hidden=true]").count() == 2 and len(before) == 5, before
        fulfill(held.pop(), change)
        page.wait_for_selector(SETTLED)
        assert page.locator(".card[data-game]").count() == 2
        moved = [(b, a) for b, a in zip(before, boxes(), strict=True) if any(abs(x - y) > 0.5 for x, y in zip(b, a, strict=True))]
        assert moved == [], (change, moved)
        assert unexpected(errors, 401) == [], errors
        page.context.close()


def test_a_cards_link_gives_the_cards_own_answer(browser: Browser):  # noqa: F811
    """The link fills in the jackpot and its cash value, and the calculator
    answers as the card does, whatever was chosen before, the other income
    too, which no address holds. The visitor and the focus go there. A direct
    visit to the address gives the same."""
    page, errors, _ = visit(browser, viewport={"width": 390, "height": 844})
    games = api(page)
    page.goto(f"{SITE}/lottery?jackpot=500000000&tickets=12500000&rate=3&filing=joint")
    page.wait_for_selector(SETTLED)
    page.click("#lottery-more > summary")

    def income() -> None:
        page.fill("#f-income", "90,000")
        page.press("#f-income", "Enter")
        page.wait_for_selector("text=on top of the other income you gave")
        page.wait_for_selector(SETTLED)

    def answers_as(g: dict) -> None:
        answer = page.request.get(f"{API}/{g['game']}/value?jackpot={g['jackpot']}&cash={g['cash']}").json()
        assert answer["total"] == g["total"], (answer, g)
        assert page.inner_text("#answer-title") == f"{g['name']}, at a {words(g['jackpot'])} jackpot"
        assert back(page) == f"{g['total']['per_dollar_after_tax'] * 100:.0f}¢", (back(page), g)
        assert [page.input_value(f"#f-{f}") for f in ("game", "jackpot", "cash", "tickets", "income", "rate", "filing")] == [
            g["game"], f"{g['jackpot'] / 1e6:g}", f"{g['cash'] / 1e6:g}", "", "", "5", "single"]

    income()
    for game, address in (("mega-millions", "/lottery?game=mega-millions&jackpot=87000000&cash=38500000"),
                          ("powerball", "/lottery?jackpot=234000000&cash=101000000")):
        link = f"{card(game)} .to-calculator"
        assert page.get_attribute(link, "href") == address
        for _ in range(2):  # and again at the same address, with an income since
            page.click(link)
            page.wait_for_url(f"{SITE}{address}")
            expect(page.locator("#answer-title")).to_contain_text(games[game]["name"])
            expect(page.locator("#f-income")).to_have_value("")
            page.wait_for_selector(SETTLED)
            page.wait_for_selector("text=with no other income. California")
            answers_as(games[game])
            assert page.evaluate("document.activeElement.textContent") == "Try any jackpot"
            assert 0 <= top(page, ".lottery-try") < 60 and top(page, "#lottery-back") < 844, top(page, ".lottery-try")
            income()
        page.goto(f"{SITE}{address}")
        page.wait_for_selector(SETTLED)
        answers_as(games[game])
        # Without the cash value it would be another answer.
        other = page.request.get(f"{API}/{game}/value?jackpot={games[game]['jackpot']}").json()
        assert other["total"] != games[game]["total"], "the cash value proves nothing here"
        page.click("#lottery-more > summary")
    assert unexpected(errors, 401) == [], errors
    page.context.close()


def test_an_old_jackpot_is_said(browser: Browser):  # noqa: F811
    """Past 36 hours by the server's clock, a warning above the cards says how
    old the jackpots are, or which one is. Not by the browser's clock."""
    page, errors, _ = visit(browser)
    for change, warns in (
        (read_ago(35.5), None),
        (read_ago(36.5), "Old These jackpots were read 36 hours ago, and may have changed since."),
        (read_ago(100), "Old These jackpots were read 4 days ago, and may have changed since."),
        (read_ago(50, "mega-millions"), "Old The Mega Millions jackpot was read 50 hours ago, and may have changed since."),
    ):
        serve(page, change)
        page.goto(f"{SITE}/lottery")
        page.wait_for_selector(SETTLED)
        assert page.locator(".card[data-game]").count() == 2
        assert (text(page, "#lottery-old") if page.locator("#lottery-old").count() else None) == warns
    assert top(page, "#now-title") < top(page, "#lottery-old") < top(page, ".cards")
    page.context.close()

    page, more, _ = visit(browser)
    page.clock.install(time=datetime.now(UTC) + timedelta(days=5))
    page.goto(f"{SITE}/lottery")
    page.wait_for_selector(SETTLED)
    assert page.locator("#lottery-old, .card-closed").count() == 0, "went by the browser's clock"
    assert unexpected(errors + more, 401) == [], errors + more
    page.context.close()


def test_closed_sales_are_said(browser: Browser):  # noqa: F811
    """Once a draw's sales have closed, its card says so, and that the next
    jackpot isn't in; the other card doesn't. It happens on a page left open,
    with no new request."""
    page, errors, _ = visit(browser)
    asked: list[str] = []
    page.on("request", lambda r: asked.append(r.url) if r.url == CURRENT else None)
    closes = datetime.now(UTC) + timedelta(seconds=90)

    def soon(body: dict) -> None:
        next(g for g in body["games"] if g["game"] == "powerball")["closes_at"] = iso(closes)

    page.clock.install()
    serve(page, soon)
    page.goto(f"{SITE}/lottery")
    page.wait_for_selector(SETTLED)
    other = text(page, card("mega-millions"))
    assert "day, " in text(page, card("powerball")) and page.locator(".card-closed").count() == 0
    page.clock.run_for(125_000)
    page.wait_for_selector(f"{card('powerball')} .card-closed")
    said = text(page, card("powerball"))
    assert said.startswith(f"Powerball Sales closed {closes:%b} {closes.day} $"), said
    assert "Next draw Its jackpot isn't in yet" in said, said
    assert text(page, card("mega-millions")) == other and len(asked) == 1, asked
    assert unexpected(errors, 401) == [], errors
    page.context.close()


def test_a_game_without_a_jackpot_has_no_card(browser: Browser):  # noqa: F811
    """The answer leaves a game out until its jackpot is in."""
    page, errors, _ = visit(browser)
    serve(page, one_game)
    page.goto(f"{SITE}/lottery")
    page.wait_for_selector(SETTLED)
    assert page.eval_on_selector_all(".card", "els => els.map(e => e.dataset.game)") == ["powerball"]
    assert unexpected(errors, 401) == [], errors
    page.context.close()


def test_no_games_no_section(browser: Browser):  # noqa: F811
    """With the service's switch off there are no games: the section goes away,
    and the page is the calculator, under the heading and the notice."""
    page, errors, _ = visit(browser)
    serve(page, no_games)
    page.goto(f"{SITE}/lottery")
    page.wait_for_selector("#lottery-now", state="detached")
    page.wait_for_selector(SETTLED)
    headings = page.eval_on_selector_all("#lottery :is(h1, h2)", "els => els.map(e => e.textContent)")
    assert headings[:3] == ["Why a lottery ticket loses money", "Try any jackpot", "Powerball, at a $1 billion jackpot"], headings
    assert page.evaluate("getComputedStyle(document.querySelector('.lottery-try')).borderTopWidth") == "0px"
    assert "right now" not in page.inner_text("#lottery") and back(page) == "60¢"
    assert unexpected(errors, 401) == [], errors
    page.context.close()


def test_the_cards_fail_alone(browser: Browser):  # noqa: F811
    """A failed request, or an answer that isn't JSON, is an alert in the
    cards' place, and Try again brings them. The calculator answers all along."""
    page, errors, _ = visit(browser)
    for handle, says in ((fail, "The lottery calculator isn't answering (503)."), (lambda r: r.abort(), "The lottery calculator didn't answer"),
                         (lambda r: r.fulfill(body="<!doctype html>"), "sent an answer this page can't use")):
        page.unroute(CURRENT)
        page.route(CURRENT, handle)
        page.goto(f"{SITE}/lottery")
        page.wait_for_selector("#now-error[role=alert]")
        page.wait_for_selector(SETTLED)
        said = text(page, "#now-error")
        assert said.startswith("The current jackpots didn't load. ") and says in said, said
        assert page.locator(".card, #lottery-error").count() == 0 and back(page) == "60¢"
        serve(page)
        page.click("#now-retry")
        page.wait_for_selector(".card[data-game]")
        page.wait_for_selector(SETTLED)
        assert page.locator("#now-error").count() == 0 and page.locator(".card[data-game]").count() == 2
    assert unexpected(errors, 401, 503) == [e for e in errors if "net::ERR_FAILED" in e], errors
    page.context.close()


# Scrolled to on a phone; on a laptop with the cards' end still in view; and in
# a window so tall that nothing has to be scrolled.
@pytest.mark.parametrize(("width", "height"), [(390, 844), (1280, 900), (1280, 2000)])
def test_nothing_pushes_a_calculator_in_use(browser: Browser, width: int, height: int):  # noqa: F811
    """While the calculator is being used, whatever comes of the cards' request
    leaves it where it is: a failure, no games, one, or old ones."""
    for come in (fail, lambda r: fulfill(r, no_games), lambda r: fulfill(r, one_game), lambda r: fulfill(r, read_ago(100))):
        page, errors, _ = visit(browser, viewport={"width": width, "height": height})
        held: list[Route] = []
        page.route(CURRENT, held.append)
        page.goto(f"{SITE}/lottery")
        page.wait_for_selector('#lottery[data-numbers="live"]')
        page.click("#f-jackpot")
        where = lambda: (top(page, "#lottery-form"), page.evaluate("scrollY"))
        before = where()
        assert (before[1] == 0) == (height == 2000), before
        come(held.pop())
        page.wait_for_selector("#lottery-now:not([aria-busy])", state="attached")
        page.wait_for_timeout(100)  # past the next frames
        assert where() == before, (come, before, where())
        said = page.inner_text("#lottery-now")
        assert ", your time (" in said or "Try again" in said or said.strip() == "", said
        assert unexpected(errors, 401, 503) == [], errors
        page.context.close()


def test_a_tab_left_open_asks_again(browser: Browser):  # noqa: F811
    """Coming back to the tab after 15 minutes asks for the jackpots again. A
    refresh that fails keeps the ones shown."""
    page, errors, _ = visit(browser)
    page.clock.install()
    serve(page)
    page.goto(f"{SITE}/lottery")
    page.wait_for_selector(SETTLED)
    come_back = lambda: page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    asked: list[str] = []
    page.on("request", lambda r: asked.append(r.url) if r.url == CURRENT else None)

    def higher(body: dict) -> None:
        next(g for g in body["games"] if g["game"] == "powerball")["jackpot"] = 345_000_000

    serve(page, higher)
    page.clock.run_for(14 * 60_000)
    come_back()
    page.wait_for_timeout(300)
    assert asked == []
    page.clock.run_for(2 * 60_000)
    come_back()
    page.wait_for_selector("text=$345 million,")
    page.unroute(CURRENT)
    page.route(CURRENT, fail)
    page.clock.run_for(16 * 60_000)
    with page.expect_response(CURRENT):
        come_back()
    page.wait_for_timeout(300)
    assert len(asked) == 2 and page.locator("#now-error").count() == 0 and "$345 million," in page.inner_text(".cards"), asked
    assert unexpected(errors, 401, 503) == [], errors
    page.context.close()


@pytest.mark.parametrize("width", [320, 390, 1280])
def test_the_cards_reflow(browser: Browser, width: int):  # noqa: F811
    """No sideways scroll, no amount broken across lines and nothing past its
    card, with the largest jackpots, a closed draw and an old answer; and a
    link, and Try again, a finger can hit."""
    def large(body: dict) -> None:
        sales_closed(body)
        read_ago(300)(body)
        for g in body["games"]:
            g.update(jackpot=1_550_000_000, cash=712_345_678)
            g["total"] = {**g["total"], "after_tax": 12.34, "before_tax": 23.45}

    page, errors, _ = visit(browser, viewport={"width": width, "height": 844})
    for change in (lambda body: None, large):
        serve(page, change)
        page.goto(f"{SITE}/lottery")
        page.wait_for_selector(SETTLED)
        found = page.evaluate(LAYOUT)
        assert found == {"scrolls": 0, "past": [], "broken": [], "tight": []}, found
        tight = page.eval_on_selector_all(".card, .card *:not(.visually-hidden, svg, svg *)", """els => els.filter((e) => {
            const [b, c] = [e.getBoundingClientRect(), e.closest(".card").getBoundingClientRect()];
            return b.right > c.right + 0.5 || e.scrollWidth > e.clientWidth + 1 && getComputedStyle(e).display !== "inline";
        }).map((e) => e.outerHTML.slice(0, 80))""")
        assert tight == [], tight
        broken = page.eval_on_selector_all(".card .whole, .card-closed, .back-value", """els => els.filter((e) => {
            const r = document.createRange(); r.selectNodeContents(e);
            return new Set([...r.getClientRects()].map((b) => Math.round(b.bottom / 4))).size > 1; }).map((e) => e.textContent)""")
        assert broken == [], broken
        high = page.eval_on_selector_all(".to-calculator", "els => els.map(e => e.getBoundingClientRect().height)")
        assert len(high) == 2 and min(high) >= 44, high
    page.unroute(CURRENT)
    page.route(CURRENT, fail)
    page.goto(f"{SITE}/lottery")
    page.wait_for_selector("#now-retry")
    assert page.evaluate("document.querySelector('#now-retry').getBoundingClientRect().height") >= 44
    assert page.evaluate(LAYOUT)["scrolls"] == 0
    assert unexpected(errors, 401, 503) == [], errors
    page.context.close()


def test_the_cards_set_no_style_attribute(browser: Browser):  # noqa: F811
    """ADR 0023: in no state."""
    page, errors, _ = visit(browser)
    for handle in (lambda r: fulfill(r, read_ago(100)), lambda r: fulfill(r, sales_closed), fail):
        page.unroute(CURRENT)
        page.route(CURRENT, handle)
        page.goto(f"{SITE}/lottery")
        page.wait_for_selector(SETTLED)
        styled = page.evaluate("() => [...document.querySelectorAll('[style], style')].map(e => e.outerHTML.slice(0, 120))")
        assert styled == [], styled
    assert unexpected(errors, 401, 503) == [], errors
    page.context.close()
