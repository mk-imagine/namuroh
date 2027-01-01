"""Where /lottery's calculator starts (ADR 0026, section 2), signed out: at the
chosen game's current jackpot and its real cash value, from the cards' own
request to GET /api/lottery/current, or at $1 billion when there's none; what
the address says of it; and what becomes of it when the game, the jackpot or
the day changes. Run by test.sh with test_lottery.py.
Environment: as test_browser.py's.
"""

import math
from datetime import UTC, datetime, timedelta

import pytest
from playwright.sync_api import Browser, Page, Route, expect
from test_app import unexpected
from test_lottery import API, BILLION, CURRENT, SETTLED, SITE, answer, back, both_games_in, browser, pick, visit  # noqa: F401 (fixtures)
from test_lottery_cards import card, fail, fulfill, iso, no_games, one_game, read_ago, serve, text, top

pytestmark = pytest.mark.before_restart

PLAIN = f"{SITE}/lottery"
# The stand-in's jackpots (tools/fixtures/lottery_feed.py).
TODAY = f"{PLAIN}?jackpot=234000000&cash=101000000"
MEGA = f"{PLAIN}?game=mega-millions&jackpot=87000000&cash=38500000"
CHOOSE = "What a dollar would give back at a jackpot you choose."
NONE = f"{CHOOSE} There's no current one, so it starts at $1 billion."
MISSED = f"{CHOOSE} Today's didn't come in time, so it starts at $1 billion."
# What a visitor sees of the numbers, each time that changes, from the first
# frame on.
SEEN = """window.__seen = [];
  const look = () => {
    const shown = (s) => [...document.querySelectorAll(s)].find((e) => e.checkVisibility());
    const now = [shown("#lottery-back")?.textContent, shown("#answer-title")?.textContent, shown("#f-jackpot")?.value].map((t) => t ?? "").join("|");
    if (now !== window.__seen.at(-1)) window.__seen.push(now);
    requestAnimationFrame(look);
  };
  requestAnimationFrame(look);"""


def gives(page: Page, query: str, game: str = "powerball") -> str:
    """What the service says of these choices, as the page's large number."""
    v = page.request.get(f"{API}/{game}/value?{query}").json()
    return f"{math.floor(v['total']['per_dollar_after_tax'] * 100 + 0.5)}¢"


def higher(body: dict) -> None:
    """Another day's Powerball."""
    next(g for g in body["games"] if g["game"] == "powerball").update(jackpot=345_000_000, cash=149_000_000)


def fields(page: Page) -> list[str]:
    return [page.input_value(f"#f-{f}") for f in ("game", "jackpot", "cash")]


def pressed(page: Page) -> list[str]:
    return page.eval_on_selector_all(".picks > [aria-pressed=true]", "els => els.map(e => e.textContent)")


def opened(page: Page, address: str = PLAIN) -> None:
    page.goto(address)
    page.wait_for_selector(SETTLED)


def enter(page: Page, field: str, typed: str) -> None:
    page.fill(f"#f-{field}", typed)
    page.press(f"#f-{field}", "Enter")


def test_it_starts_at_the_games_current_jackpot(browser: Browser):  # noqa: F811
    """With its real cash value, from the cards' own answer: one request for
    both. So it answers as the card does, and the address stays plain."""
    page, errors, asked = visit(browser)
    current: list[str] = []
    page.on("request", lambda r: current.append(r.url) if r.url == CURRENT else None)
    for address, game, name, dollars, query in (
        (PLAIN, "powerball", "Powerball", "$234 million", "jackpot=234000000&cash=101000000"),
        (f"{PLAIN}?game=mega-millions", "mega-millions", "Mega Millions", "$87 million", "jackpot=87000000&cash=38500000"),
    ):
        asked.clear()
        current.clear()
        opened(page, address)
        assert current == [CURRENT] and page.url == address, (current, page.url)
        assert [a for a in asked if "/value" in a or "/payout" in a].count(f"/{game}/value?{query}") == 1 and len(asked) == 5, asked
        g = next(g for g in page.request.get(CURRENT).json()["games"] if g["game"] == game)
        assert back(page) == gives(page, query, game) == f"{g['total']['per_dollar_after_tax'] * 100:.0f}¢"
        assert page.inner_text("#answer-title") == f"{name}, at today's {dollars} jackpot"
        assert text(page, "#lottery-start") == f"{CHOOSE} It starts at today's jackpot."
        assert fields(page) == [game, *(f"{int(v.split('=')[1]) / 1e6:g}" for v in query.split("&"))]
        assert pressed(page) == [f"Today's jackpot: {dollars}"]
        # Nobody typed the cash value, so nothing says "you gave".
        assert f"with a cash value of ${g['cash'] / 1e6:g} million" in page.inner_text("#lottery-readout")
        assert "you gave" not in page.inner_text("#lottery")
    # An address that gives a jackpot doesn't wait for the current ones.
    held: list[Route] = []
    page.route(CURRENT, held.append)
    page.goto(BILLION)
    page.wait_for_selector(".lottery-example", state="detached")
    assert back(page) == "60¢" and page.is_enabled("#f-jackpot")
    page.wait_for_selector('#lottery[data-numbers="live"]')
    assert len(held) == 1 and text(page, "#lottery-start") == CHOOSE, "says there's none before it knows"
    assert unexpected(errors, 401) == [], errors
    page.context.close()


@pytest.mark.parametrize("width", [390, 1280])
def test_no_number_gives_way_to_another(browser: Browser, width: int):  # noqa: F811
    """From the first frame, with the scripts still loading and then while the
    jackpots are awaited, there's no number, and nothing to press: the worked
    example is for scripts off. The choices hardly move when the numbers come."""
    page, errors, _ = visit(browser, viewport={"width": width, "height": 900})
    page.add_init_script(SEEN)
    scripts: list[Route] = []
    held: list[Route] = []
    page.route("**/assets/*.js", scripts.append)
    page.route(CURRENT, held.append)

    def empty() -> None:
        assert page.locator("#lottery-back:visible, #lottery .numbers:visible, #lottery-assume:visible").count() == 0
        said = page.inner_text("#lottery")
        assert "¢" not in said and "$1 billion jackpot" not in said and "starts at" not in said, said
        expect(page.locator(".lottery-main > .is-waiting")).to_have_count(2)
        assert page.input_value("#f-jackpot") == "" and page.is_disabled("#f-jackpot") and pressed(page) == []
        assert page.locator(".picks > button:visible").count() == 4

    page.goto(PLAIN, wait_until="commit")
    page.locator(".lottery-main > .is-waiting").first.wait_for()
    page.wait_for_timeout(300)
    empty()
    page.unroute("**/assets/*.js")
    while scripts:
        scripts.pop().continue_()
    page.wait_for_selector(".lottery-example", state="detached")
    empty()
    before = top(page, "#lottery-form")
    page.wait_for_timeout(300)
    assert len(held) == 1, held
    fulfill(held.pop())
    page.wait_for_selector(SETTLED)
    assert abs(top(page, "#lottery-form") - before) < 48, (before, top(page, "#lottery-form"))
    page.wait_for_timeout(100)  # a frame or two
    seen = [s for s in page.evaluate("__seen") if s.strip("|")]
    assert seen[-1] == f"{back(page)}|Powerball, at today's $234 million jackpot|234" and all(s == "||234" for s in seen[:-1]), seen
    assert unexpected(errors, 401) == [], errors
    page.context.close()


def test_with_no_current_jackpot_it_starts_at_a_billion(browser: Browser):  # noqa: F811
    """With the switch off, the game not in the answer, or a request that
    fails, at $1 billion, and the words say why. The address stays plain, and
    there's no button for a jackpot that isn't there."""
    page, errors, asked = visit(browser)
    mega = f"{PLAIN}?game=mega-millions"
    for come, address, says, shows in (
        (lambda r: fulfill(r, no_games), PLAIN, NONE, "60¢"),
        (lambda r: fulfill(r, one_game), mega, NONE, "40¢"),
        (fail, PLAIN, MISSED, "60¢"),
        (lambda r: r.abort(), mega, MISSED, "40¢"),
        (lambda r: r.fulfill(body="<!doctype html>"), PLAIN, MISSED, "60¢"),
    ):
        page.unroute(CURRENT)
        page.route(CURRENT, come)
        opened(page, address)
        name = "Mega Millions" if address == mega else "Powerball"
        assert text(page, "#lottery-start") == says and back(page) == shows, (says, text(page, "#lottery-start"))
        assert page.inner_text("#answer-title") == f"{name}, at a $1 billion jackpot"
        assert fields(page)[1:] == ["1,000", ""] and pressed(page) == ["$1 billion"] and page.url == address
        assert page.locator("#lottery-pick-now").count() == 0
    assert unexpected(errors, 401, 503) == [e for e in errors if "net::ERR_FAILED" in e], errors
    page.context.close()


def test_it_waits_three_seconds_for_it(browser: Browser):  # noqa: F811
    """Past that it starts at $1 billion. An answer that comes later is for the
    cards, and brings the button, but doesn't change the numbers; the button
    does, and then the address says so."""
    page, errors, _ = visit(browser)
    page.add_init_script(SEEN)
    page.clock.install()
    held: list[Route] = []
    page.route(CURRENT, held.append)
    page.goto(PLAIN)
    page.wait_for_selector(".lottery-example", state="detached")
    page.clock.run_for(1_500)
    page.wait_for_timeout(100)
    assert page.locator("#lottery-back").count() == 0 and len(held) == 1
    page.clock.run_for(1_500)
    page.wait_for_selector("#lottery-back", timeout=2_000)
    assert text(page, "#lottery-start") == MISSED and page.is_enabled("#f-jackpot")
    page.wait_for_selector('#lottery[data-numbers="live"]')
    assert back(page) == "60¢" and pressed(page) == ["$1 billion"]
    fulfill(held.pop())
    page.wait_for_selector(card("powerball"))
    page.wait_for_selector(SETTLED)
    page.clock.run_for(1_000)
    assert back(page) == "60¢" and text(page, "#lottery-start") == MISSED and page.url == PLAIN
    assert {s.split("|")[0] for s in page.evaluate("__seen")} == {"", "60¢"}, page.evaluate("__seen")
    pick(page, "Today's jackpot: $234 million")
    page.wait_for_url(TODAY)
    page.wait_for_selector(SETTLED)
    assert back(page) == "25¢" and page.inner_text("#answer-title") == "Powerball, at today's $234 million jackpot"
    assert unexpected(errors, 401) == [], errors
    page.context.close()


def test_any_change_puts_the_jackpot_in_the_address(browser: Browser):  # noqa: F811
    """A plain address means today's jackpot, so once anything is chosen it
    carries the one the numbers are for, and its cash value, $1 billion too.
    What changes nothing leaves it plain. Another day, the link still shows
    what it showed."""
    page, errors, _ = visit(browser)
    shown = {}
    for act, address in (
        (lambda: page.select_option("#f-rate", "3"), f"{TODAY}&rate=3"),
        (lambda: page.select_option("#f-filing", "joint"), f"{TODAY}&filing=joint"),
        (lambda: enter(page, "tickets", "12.5"), f"{PLAIN}?jackpot=234000000&tickets=12500000&cash=101000000"),
        (lambda: page.check("#f-option"), f"{PLAIN}?jackpot=234000000&option=power-play&cash=101000000"),
        (lambda: enter(page, "cash", "90"), f"{PLAIN}?jackpot=234000000&cash=90000000"),
        (lambda: enter(page, "cash", ""), f"{PLAIN}?jackpot=234000000"),
        (lambda: enter(page, "income", "90,000"), TODAY),
        (lambda: pick(page, "$1 billion"), BILLION),
    ):
        opened(page)
        page.click("#lottery-more > summary")
        act()
        page.wait_for_url(address)
        page.wait_for_selector(SETTLED)
        shown[address] = (back(page), fields(page))
    assert shown[BILLION][0] == "60¢"

    opened(page)
    page.click("#lottery-more > summary")
    for act in (lambda: page.press("#f-jackpot", "Enter"), lambda: enter(page, "jackpot", "234.0"), lambda: enter(page, "jackpot", "0"),
                lambda: enter(page, "jackpot", "234"), lambda: pick(page, "Today's jackpot: $234 million"), lambda: page.locator("#lottery-plot").click()):
        act()
        page.wait_for_timeout(500)  # past the pause after the last key
        assert page.url == PLAIN

    serve(page, higher)
    del shown[TODAY]  # the other income isn't in a link
    for address, was in shown.items():
        opened(page, address)
        assert (back(page), fields(page)) == was, address
        assert "at a $" in page.inner_text("#answer-title"), page.inner_text("#answer-title")
    opened(page)
    assert page.input_value("#f-jackpot") == "345"
    assert unexpected(errors, 401) == [], errors
    page.context.close()


def test_another_game_from_its_own_current_jackpot(browser: Browser):  # noqa: F811
    """While the jackpot is today's, another game brings its own, and the other
    choices stay. One that was typed or picked stays too, $1 billion included.
    A game with no current jackpot starts at $1 billion, and the words say so."""
    page, errors, _ = visit(browser)
    game = lambda to: page.select_option("#f-game", to)

    def at(address: str, title: str, shows: list[str]) -> None:
        page.wait_for_url(address)
        page.wait_for_selector(SETTLED)
        assert page.inner_text("#answer-title") == title and fields(page)[1:] == shows, (page.inner_text("#answer-title"), fields(page))

    opened(page)
    for _ in range(2):  # from a plain address, and from one that has today's
        game("mega-millions")
        at(MEGA, "Mega Millions, at today's $87 million jackpot", ["87", "38.5"])
        assert back(page) == gives(page, "jackpot=87000000&cash=38500000", "mega-millions")
        game("powerball")
        at(TODAY, "Powerball, at today's $234 million jackpot", ["234", "101"])
    page.click("#lottery-more > summary")
    enter(page, "tickets", "12.5")
    page.wait_for_url(f"{PLAIN}?jackpot=234000000&tickets=12500000&cash=101000000")
    game("mega-millions")
    at(f"{PLAIN}?game=mega-millions&jackpot=87000000&tickets=12500000&cash=38500000", "Mega Millions, at today's $87 million jackpot", ["87", "38.5"])

    for choose, query, dollars, shows in ((lambda: enter(page, "jackpot", "500"), "jackpot=500000000", "$500 million", "500"),
                                          (lambda: pick(page, "$1 billion"), "jackpot=1000000000", "$1 billion", "1,000"),
                                          # Today's jackpot, typed: the cash value isn't its own.
                                          (lambda: (pick(page, "$1 billion"), enter(page, "jackpot", "234")), "jackpot=234000000", "$234 million", "234")):
        opened(page)
        choose()
        page.wait_for_url(f"{PLAIN}?{query}")
        game("mega-millions")
        at(f"{PLAIN}?game=mega-millions&{query}", f"Mega Millions, at a {dollars} jackpot", [shows, ""])

    serve(page, one_game)
    opened(page)
    game("mega-millions")
    at(f"{PLAIN}?game=mega-millions&jackpot=1000000000", "Mega Millions, at a $1 billion jackpot", ["1,000", ""])
    assert text(page, "#lottery-start") == NONE and page.locator("#lottery-pick-now").count() == 0
    assert unexpected(errors, 401) == [], errors
    page.context.close()


def test_a_cash_value_goes_with_its_jackpot(browser: Browser):  # noqa: F811
    """Whether the page filled it in, a card's link or an address brought it,
    or it was typed: another jackpot, typed or picked, is answered with its own
    cash value, worked out. A refused jackpot isn't another."""
    page, errors, asked = visit(browser)

    def typed() -> None:
        opened(page, BILLION)
        page.click("#lottery-more > summary")
        assert "another jackpot clears it" in page.inner_text("#h-cash")
        enter(page, "cash", "430")
        page.wait_for_url(f"{BILLION}&cash=430000000")

    def followed() -> None:
        opened(page, BILLION)
        page.click(f"{card('powerball')} .to-calculator")
        page.wait_for_url(TODAY)

    for begin, cash in ((lambda: opened(page), "101"), (followed, "101"), (lambda: opened(page, TODAY), "101"), (typed, "430")):
        for another in (lambda: enter(page, "jackpot", "500"), lambda: pick(page, "$500 million")):
            begin()
            page.wait_for_selector(SETTLED)
            assert page.input_value("#f-cash") == cash
            enter(page, "jackpot", "0")
            page.wait_for_selector("#p-jackpot")
            assert page.input_value("#f-cash") == cash
            asked.clear()
            another()
            page.wait_for_url(f"{PLAIN}?jackpot=500000000")
            page.wait_for_selector(SETTLED)
            assert sorted(asked) == ["/powerball/payout?jackpot=500000000", "/powerball/value?jackpot=500000000"], asked
            assert page.input_value("#f-cash") == "" and back(page) == "38¢" == gives(page, "jackpot=500000000")
            assert "is worked out from the jackpot, at 5% a year" in page.inner_text("#lottery-assume")
    # The cash value makes a difference, or this would prove nothing.
    assert gives(page, "jackpot=500000000&cash=101000000") != "38¢"
    assert unexpected(errors, 401) == [], errors
    page.context.close()


@pytest.mark.parametrize("width", [320, 390, 1280])
def test_the_way_back_to_todays_jackpot(browser: Browser, width: int):  # noqa: F811
    """The first of the buttons, on a row of its own over the other four, in
    one line. It brings the jackpot and its cash value back, and leaves the
    other choices as they are."""
    page, errors, _ = visit(browser, viewport={"width": width, "height": 844})
    opened(page, f"{PLAIN}?jackpot=500000000&rate=3")
    now = page.locator("#lottery-pick-now")
    assert now.inner_text() == "Today's jackpot: $234 million" and pressed(page) == ["$500 million"]
    group, first, *four = [page.evaluate("(e) => { const b = e.getBoundingClientRect(); return [b.left, b.right, b.top, b.bottom]; }", e)
                           for e in [page.query_selector(".picks"), *page.query_selector_all(".picks > button")]]
    assert len(four) == 4 and abs(first[0] - group[0]) < 1 and abs(first[1] - group[1]) < 1, (group, first)
    assert all(first[3] < f[2] for f in four) and first[3] - first[2] < 46, (first, four)
    assert len({round(f[2]) for f in four}) == (1 if width == 1280 else 2), four
    now.click()
    page.wait_for_url(f"{TODAY}&rate=3")
    page.wait_for_selector(SETTLED)
    assert fields(page) == ["powerball", "234", "101"] and pressed(page) == ["Today's jackpot: $234 million"]
    # With the cash value given, the rate moves something else.
    page.click("#lottery-more > summary")
    assert page.inner_text("#h-rate").endswith("it changes only the curve, and what the payments are worth today.")
    # Today's can be one of the four as well: then both are the one chosen, and
    # picking it again doesn't take its cash value away.
    serve(page, lambda body: next(g for g in body["games"] if g["game"] == "powerball").update(jackpot=1_000_000_000, cash=430_000_000))
    opened(page)
    for _ in range(2):
        assert pressed(page) == ["Today's jackpot: $1 billion", "$1 billion"] and fields(page)[1:] == ["1,000", "430"]
        assert page.inner_text("#answer-title") == "Powerball, at today's $1 billion jackpot" and page.url == PLAIN
        pick(page, "$1 billion")
        page.wait_for_timeout(300)
    opened(page, BILLION)
    assert pressed(page) == ["$1 billion"] and page.inner_text("#answer-title") == "Powerball, at a $1 billion jackpot"
    assert unexpected(errors, 401) == [], errors
    page.context.close()


def test_a_refresh_moves_only_a_calculator_not_in_use(browser: Browser):  # noqa: F811
    """When the tab comes back after 15 minutes, an untouched calculator
    follows the new jackpot, at the same plain address. One that was used, if
    only to read the curve, keeps its numbers, and its address takes their
    jackpot; the button has the new one."""
    def refresh(page: Page) -> None:
        serve(page, higher)
        page.clock.run_for(16 * 60_000)
        page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        expect(page.locator(card("powerball"))).to_contain_text("$345 million")
        page.wait_for_selector(SETTLED)

    plot = lambda page: page.locator("#lottery-plot").click()
    for use, address, title, shows in (
        (None, PLAIN, "Powerball, at today's $345 million jackpot", ["345", "149"]),
        (plot, TODAY, "Powerball, at a $234 million jackpot", ["234", "101"]),
        (lambda page: page.focus("#f-game"), TODAY, "Powerball, at a $234 million jackpot", ["234", "101"]),
        (lambda page: page.select_option("#f-rate", "3"), f"{TODAY}&rate=3", "Powerball, at a $234 million jackpot", ["234", "101"]),
    ):
        page, errors, asked = visit(browser)
        page.clock.install()
        serve(page)
        opened(page)
        if use:
            page.click("#lottery-more > summary")
            use(page)
            page.wait_for_timeout(300)
            page.wait_for_selector(SETTLED)
        before = back(page)
        asked.clear()
        refresh(page)
        expect(page.locator("#answer-title")).to_have_text(title)
        page.wait_for_url(address)
        page.wait_for_selector(SETTLED)
        assert fields(page)[1:] == shows, fields(page)
        assert page.inner_text("#lottery-pick-now") == "Today's jackpot: $345 million"
        if use:
            assert asked == [] and back(page) == before and text(page, "#lottery-start") == CHOOSE, asked
            pick(page, "Today's jackpot: $345 million")
            expect(page.locator("#answer-title")).to_have_text("Powerball, at today's $345 million jackpot")
        else:
            assert back(page) == gives(page, "jackpot=345000000&cash=149000000") != before
        assert unexpected(errors, 401) == [], errors
        page.context.close()

    # The same jackpot again: there's nothing to keep, so the address is plain.
    page, errors, asked = visit(browser)
    page.clock.install()
    opened(page)
    plot(page)
    asked.clear()
    page.clock.run_for(16 * 60_000)
    with page.expect_response(CURRENT):
        page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    page.wait_for_timeout(300)
    assert page.url == PLAIN and asked == [] and "today's" in page.inner_text("#answer-title")
    assert unexpected(errors, 401) == [], errors
    page.context.close()


@pytest.mark.parametrize("width", [320, 390, 1280])
def test_todays_is_said_only_while_it_is(browser: Browser, width: int):  # noqa: F811
    """Once the draw's sales have closed, the next one's jackpot isn't in yet,
    and an old one may have changed: it's the latest, not today's. On a page
    left open the words change by themselves, and nothing else does: no number,
    no place, and nothing for a screen reader to hear again."""
    page, errors, asked = visit(browser, viewport={"width": width, "height": 844})
    closes = datetime.now(UTC) + timedelta(seconds=90)

    def soon(body: dict) -> None:
        next(g for g in body["games"] if g["game"] == "powerball")["closes_at"] = iso(closes)

    page.clock.install()
    serve(page, soon)
    opened(page)
    page.click("#f-jackpot")
    words = lambda: [page.inner_text("#answer-title"), text(page, "#lottery-start"), page.inner_text("#lottery-pick-now")]
    assert words() == ["Powerball, at today's $234 million jackpot", f"{CHOOSE} It starts at today's jackpot.", "Today's jackpot: $234 million"]
    still = lambda: [top(page, s) for s in ("#answer-title", "#lottery-back", "#f-jackpot", "#lottery-curve")] + [back(page), page.text_content("#lottery-status")]
    before = still()
    page.evaluate("""() => { window.__said = 0; new MutationObserver(() => window.__said++).observe(
        document.querySelector("#lottery-status"), { childList: true, subtree: true, characterData: true }); }""")
    asked.clear()
    page.clock.run_for(125_000)
    expect(page.locator("#answer-title")).to_have_text("Powerball, at the latest $234 million jackpot")
    assert words()[1:] == [f"{CHOOSE} It starts at the latest jackpot: the next isn't in yet.", "Latest jackpot: $234 million"]
    assert still() == before and page.evaluate("__said") == 0 and asked == [] and page.url == PLAIN
    assert pressed(page) == ["Latest jackpot: $234 million"]

    serve(page, read_ago(50))
    opened(page)
    assert words() == ["Powerball, at the latest $234 million jackpot", f"{CHOOSE} It starts at the latest jackpot we have, read 50 hours ago.",
                       "Latest jackpot: $234 million"]
    assert page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth") == 0
    assert unexpected(errors, 401) == [], errors
    page.context.close()
