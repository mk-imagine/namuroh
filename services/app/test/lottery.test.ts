// The lottery calculator's choices, requests, curve and words (src/lottery/,
// ADR 0026), and its worked example, which are the service's own answers.
// The limits, the defaults and the example are held to the contract the build
// generated its types from (LOTTERY_CONTRACT, /contracts/lottery.json in the
// test stage), the example with Ajv, which the app itself doesn't carry.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { describe, it } from "node:test";
import { Ajv2020 } from "ajv/dist/2020.js";
import addFormats from "ajv-formats";
import type { Current, CurrentGame, Curve, Game, Payout, Value } from "../src/contract/lottery.ts";
import {
  changed,
  type Choices,
  CURVE,
  DEFAULTS,
  FILINGS,
  GAMES,
  JACKPOTS,
  LIMITS,
  lotteryHref,
  RATES,
  readChoices,
  readTyped,
  requests,
  settle,
  showTyped,
  textsOf,
} from "../src/lottery/choices.ts";
import { choicesOf, closed, inOrder, isAt, nowWords, oldWords, partsOf, readAt, startAt, startWords, whichWord } from "../src/lottery/current.ts";
import {
  between,
  cents,
  centsSpoken,
  count,
  dateText,
  dayText,
  exactly,
  inDollars,
  inMillions,
  money,
  monthText,
  percent,
  shortDayText,
  tenths,
} from "../src/lottery/format.ts";
import { at, caption, curveLabel, lines, nearest, peak, readout, scale, steps, x, y } from "../src/lottery/plot.ts";
import { backWords, failureWords, multiplierWords, payoutWords, settledWords, stillWords, ticketsWords, unknownWords, whyAbove } from "../src/lottery/words.ts";

const contract = JSON.parse(readFileSync(process.env.LOTTERY_CONTRACT ?? "/contracts/lottery.json", "utf8"));
const example = JSON.parse(readFileSync(new URL("../src/lottery/example.json", import.meta.url), "utf8")) as {
  rules: Game;
  value: Value;
  curve: Curve;
  alone: Curve;
  payout: Payout;
};
const copy = <T>(of: T): T => structuredClone(of);
const query = (address: string) => Object.fromEntries(new URL(address, "https://namuroh.test").searchParams);
const ALL: Choices = {
  game: "powerball",
  jackpot: 1_500_000_000,
  tickets: 0,
  option: "power-play",
  cash: 600_000_000,
  rate: 3,
  filing: "joint",
};

describe("the choices and the contract", () => {
  const { ValueQuery, CurveQuery, PayoutQuery } = contract.$defs;
  // A field's own limits, or those of the definition it refers to.
  const range = (query: { properties: Record<string, { $ref?: string }> }, name: string) => {
    const field = query.properties[name]!;
    const { minimum, maximum } = { ...contract.$defs[field.$ref?.split("/").at(-1) ?? ""], ...field };
    assert.ok(typeof minimum === "number" && typeof maximum === "number", name);
    return { min: minimum, max: maximum };
  };

  it("take the same range of numbers", () => {
    for (const q of [ValueQuery, PayoutQuery]) for (const f of ["jackpot", "cash", "income"] as const) assert.deepEqual(range(q, f), LIMITS[f]);
    assert.deepEqual(range(ValueQuery, "tickets"), LIMITS.tickets);
    const within = (n: number, r: { min: number; max: number }) => assert.ok(n >= r.min && n <= r.max, `${n} in ${JSON.stringify(r)}`);
    for (const j of JACKPOTS) within(j, LIMITS.jackpot);
    for (const q of [ValueQuery, CurveQuery, PayoutQuery]) for (const r of RATES) within(r, range(q, "rate"));
    within(CURVE.min, range(CurveQuery, "min_jackpot"));
    within(CURVE.max, range(CurveQuery, "max_jackpot"));
    within(CURVE.points, range(CurveQuery, "points"));
  });

  it("leave out of a request only what the contract has the same default for", () => {
    for (const q of [ValueQuery, CurveQuery, PayoutQuery]) {
      assert.equal(q.properties.rate.default, DEFAULTS.rate);
      assert.equal(q.properties.filing.default, DEFAULTS.filing);
      assert.equal(q.properties.income.default, 0);
    }
  });

  it("offer the contract's filings, and games it can name", () => {
    // Which games there are is the service's: the browser test compares.
    for (const g of GAMES) assert.match(g.id, new RegExp(contract.$defs.GameId.pattern));
    assert.deepEqual(FILINGS.map((f) => f.id).sort(), [...contract.$defs.Filing.enum].sort());
  });
});

describe("what's typed", () => {
  const value = (field: Parameters<typeof readTyped>[0], text: string) => {
    const r = readTyped(field, text);
    return r.ok ? r.value : r.problem;
  };

  it("is whole dollars, from millions", () => {
    assert.equal(value("jackpot", "1000"), 1_000_000_000);
    assert.equal(value("jackpot", "1,000"), 1_000_000_000);
    assert.equal(value("jackpot", " $1,234.5 "), 1_234_500_000);
    assert.equal(value("jackpot", "1."), 1_000_000);
    assert.equal(value("cash", ".5"), 500_000);
    assert.equal(value("tickets", "0"), 0);
    assert.equal(value("tickets", "0.000001"), 1);
    assert.equal(value("income", "80,000"), 80_000);
    assert.equal(value("income", "80000.00"), 80_000);
  });

  it("isn't rounded on the way: 1.1 million is 1,100,000, and 4.35 is 4,350,000", () => {
    for (let n = 1; n < 1000; n++) assert.equal(value("jackpot", `${n}.${String(n).padStart(6, "0")}`), n * 1_000_000 + n);
    assert.equal(value("jackpot", "1.1"), 1_100_000);
    assert.equal(value("jackpot", "4.35"), 4_350_000);
  });

  it("empty is no number: the estimate's, the rate's, no income; but a jackpot is asked for", () => {
    for (const f of ["tickets", "cash", "income"] as const) assert.equal(value(f, " "), null);
    assert.match(String(value("jackpot", "")), /^Type a jackpot\./);
  });

  it("is refused when it isn't a number, a comma misplaced included", () => {
    for (const t of ["1,5", "1,0000", ",100", "1e3", "-5", "+5", "1.5.2", "0x10", "Infinity", "NaN", "1 000", "١٠٠", ".", "one", "5%"]) {
      assert.match(String(value("jackpot", t)), /^Type a number/, t);
    }
  });

  it("is refused past a dollar, and out of the contract's range", () => {
    assert.match(String(value("jackpot", "1.0000001")), /6 digits/);
    assert.equal(value("jackpot", "1.0000000"), 1_000_000);
    assert.match(String(value("income", "80000.5")), /^Whole dollars/);
    for (const [f, t] of [["jackpot", "0.999999"], ["jackpot", "10000.000001"], ["cash", "0"], ["tickets", "2000.1"], ["income", "10000001"], ["jackpot", "9".repeat(400)]] as const) {
      assert.match(String(value(f, t)), /^(Between|More than)/, `${f} ${t}`);
    }
    assert.equal(value("jackpot", "1"), 1_000_000);
    assert.equal(value("jackpot", "10,000"), 10_000_000_000);
  });

  it("reads back from what's shown", () => {
    for (const n of [1_000_000, 1_000_000_000, 1_234_567_890, 61_300_000, 10_000_000_000]) assert.equal(value("jackpot", showTyped("jackpot", n)), n);
    assert.equal(showTyped("jackpot", 1_234_500_000), "1,234.5");
    assert.equal(showTyped("tickets", 1), "0.000001");
    assert.equal(showTyped("income", 80_000), "80,000");
    assert.equal(showTyped("cash", null), "");
  });
});

describe("taking in what's typed", () => {
  const texts = { ...textsOf(DEFAULTS), income: "" };

  it("changes what's right, and keeps the last value of what isn't", () => {
    const r = settle({ jackpot: "1500", tickets: "lots", cash: "", income: "80,000" }, { ...DEFAULTS, tickets: 5 }, 0);
    assert.deepEqual(r.choices, { ...DEFAULTS, jackpot: 1_500_000_000, tickets: 5 });
    assert.equal(r.income, 80_000);
    assert.deepEqual(Object.keys(r.problems), ["tickets"]);
  });

  it("emptied, a field goes back to its default", () => {
    assert.deepEqual(settle(texts, ALL, 80_000), { choices: { ...ALL, jackpot: DEFAULTS.jackpot, tickets: null, cash: null }, income: 0, problems: {}, texts });
    assert.equal(settle({ ...texts, income: "x" }, DEFAULTS, 80_000).income, 80_000);
  });

  it("refuses a cash value above the jackpot", () => {
    const larger = settle({ ...texts, cash: "1,001" }, DEFAULTS, 0);
    assert.deepEqual([larger.choices, Object.keys(larger.problems)], [DEFAULTS, ["cash"]]);
    assert.deepEqual(settle({ ...texts, cash: "1,000" }, DEFAULTS, 0).problems, {});
  });

  it("lets a cash value go with the jackpot it was for, whoever gave it", () => {
    const was = { ...DEFAULTS, jackpot: 234_000_000, cash: 101_000_000 };
    const at = (jackpot: string, cash = "101") => {
      const r = settle({ ...texts, jackpot, cash }, was, 0);
      return [r.choices.jackpot, r.choices.cash, r.texts.cash, Object.keys(r.problems)];
    };
    assert.deepEqual(at("500"), [500_000_000, null, "", []]);
    assert.deepEqual(at("90"), [90_000_000, null, "", []], "one above the new jackpot is no problem either");
    assert.deepEqual(at("234"), [234_000_000, 101_000_000, "101", []], "the same jackpot keeps it");
    assert.deepEqual(at("x"), [234_000_000, 101_000_000, "101", ["jackpot"]], "a refused jackpot keeps it");
    assert.deepEqual(at("500", "210"), [500_000_000, 210_000_000, "210", []], "one given with the new jackpot stays");
    assert.deepEqual(at("500", "501"), [500_000_000, null, "501", ["cash"]]);
    assert.deepEqual(at("500", "x"), [500_000_000, null, "x", ["cash"]], "a refused one is still there to correct");
  });
});

describe("the screen's address", () => {
  const CURRENT = { jackpot: 234_000_000, cash: 101_000_000 };

  it("leaves the defaults out, but never the jackpot, and reads back what it wrote", () => {
    assert.equal(lotteryHref(DEFAULTS), "/lottery?jackpot=1000000000");
    assert.equal(lotteryHref({ ...DEFAULTS, game: "mega-millions", jackpot: 1_500_000_000 }), "/lottery?game=mega-millions&jackpot=1500000000");
    for (const c of [DEFAULTS, ALL]) {
      assert.deepEqual(readChoices(query(lotteryHref(c)), () => CURRENT), { choices: c, unknown: [], follows: false });
    }
  });

  it("with no jackpot follows the game's current one, with its cash value", () => {
    const start = (game: string) => (game === "powerball" ? CURRENT : { jackpot: 87_000_000, cash: 38_500_000 });
    assert.deepEqual(readChoices({}, start), { choices: { ...DEFAULTS, ...CURRENT }, unknown: [], follows: true });
    assert.deepEqual(readChoices({ game: "mega-millions", rate: "3" }, start).choices, { ...DEFAULTS, game: "mega-millions", rate: 3, ...start("mega-millions") });
    assert.deepEqual(readChoices({}), { choices: DEFAULTS, unknown: [], follows: true }, "none: the default");
    // It's written back with neither, whatever they are, and the rest kept.
    assert.equal(lotteryHref({ ...DEFAULTS, ...CURRENT }, true), "/lottery");
    assert.equal(lotteryHref({ ...DEFAULTS, ...CURRENT, game: "mega-millions", rate: 3 }, true), "/lottery?game=mega-millions&rate=3");
    // A cash value with no jackpot would go with another one tomorrow.
    assert.deepEqual(readChoices({ cash: "90000000" }, start), { choices: { ...DEFAULTS, ...CURRENT }, unknown: ["cash"], follows: true });
  });

  it("falls back to the default for a value that isn't one, and says which", () => {
    const wrong = { game: "euro", jackpot: "1e9", tickets: "-1", option: "megaplier", cash: "1.5", rate: "9", filing: "both" };
    assert.deepEqual(readChoices(wrong), {
      choices: DEFAULTS,
      unknown: ["game", "jackpot", "tickets", "option", "cash", "rate", "filing"],
      follows: true,
    });
    for (const jackpot of ["999999", "10000000001", "01000000000", "1,000,000,000", " 1000000000", "1000000000.0"]) {
      assert.deepEqual(readChoices({ jackpot }).unknown, ["jackpot"], jackpot);
    }
    assert.deepEqual(readChoices({ jackpot: "", rate: "5" }), { choices: DEFAULTS, unknown: [], follows: true });
    assert.deepEqual(readChoices({ game: "mega-millions", option: "power-play" }).unknown, ["option"]);
    assert.deepEqual(readChoices({ jackpot: "1000000", cash: "1000001" }).unknown, ["cash"]);
  });

  it("never has an income: not read, not written, by any input", () => {
    const income = 81_234;
    const read = readChoices({ income: String(income), jackpot: "2000000000" });
    assert.deepEqual(Object.keys(read.choices).sort(), Object.keys(DEFAULTS).sort());
    assert.deepEqual(read.unknown, []);
    const typed = settle({ ...textsOf(ALL), income: String(income) }, ALL, income);
    assert.equal(typed.income, income);
    // Even handed one, the builder writes only the names it knows.
    for (const c of [read.choices, typed.choices, { ...ALL, income } as Choices]) {
      assert.doesNotMatch(lotteryHref(c), /income|81.?234/);
    }
  });
});

describe("the requests", () => {
  const from = (c: Partial<Choices>, income = 0) => requests({ ...DEFAULTS, ...c }, income);
  const after = (c: Partial<Choices>, income = 0) => changed(from({}), from(c, income));

  it("are the contract's, with whole numbers", () => {
    assert.deepEqual(from({}), {
      rules: "/api/lottery/games/powerball",
      value: "/api/lottery/games/powerball/value?jackpot=1000000000",
      curve: "/api/lottery/games/powerball/curve?min_jackpot=60000000&max_jackpot=2040000000&points=100",
      alone: "/api/lottery/games/powerball/curve?min_jackpot=60000000&max_jackpot=2040000000&points=100&tickets=0",
      payout: "/api/lottery/games/powerball/payout?jackpot=1000000000",
    });
    const all = requests(ALL, 80_000);
    assert.equal(all.value, "/api/lottery/games/powerball/value?jackpot=1500000000&tickets=0&option=power-play&cash=600000000&rate=3&filing=joint&income=80000");
    assert.deepEqual(query(all.payout), { jackpot: "1500000000", cash: "600000000", rate: "3", filing: "joint", income: "80000" });
    // The curve takes no cash value, and no tickets but the 0 of its own.
    assert.deepEqual(Object.keys(query(all.curve)), ["min_jackpot", "max_jackpot", "points", "option", "rate", "filing", "income"]);
    assert.equal(query(all.alone).tickets, "0");
    const { ValueQuery, CurveQuery, PayoutQuery } = contract.$defs;
    for (const [path, shape] of [[all.value, ValueQuery], [all.curve, CurveQuery], [all.alone, CurveQuery], [all.payout, PayoutQuery]] as const) {
      for (const name of Object.keys(query(path))) assert.ok(name in shape.properties, `${path}: ${name}`);
    }
  });

  it("ask only for what a change touches (ADR 0026, section 7)", () => {
    assert.deepEqual(changed(null, from({})), ["rules", "value", "curve", "alone", "payout"]);
    assert.deepEqual(after({ game: "mega-millions" }), ["rules", "value", "curve", "alone", "payout"]);
    assert.deepEqual(after({ jackpot: 2_000_000_000 }), ["value", "payout"]);
    assert.deepEqual(after({ cash: 400_000_000 }), ["value", "payout"]);
    assert.deepEqual(after({ tickets: 0 }), ["value"]);
    assert.deepEqual(after({ option: "power-play" }), ["value", "curve", "alone"]);
    for (const four of [after({ rate: 4 }), after({ filing: "joint" }), after({}, 80_000)]) {
      assert.deepEqual(four, ["value", "curve", "alone", "payout"]);
    }
    assert.deepEqual(after({}), []);
  });
});

describe("the numbers' formats", () => {
  it("cents under a dollar, dollars and cents from there", () => {
    assert.deepEqual([0, 0.0951, 0.595391, 0.994, 0.995, 1, 1.1216].map(cents), ["0¢", "10¢", "60¢", "99¢", "$1.00", "$1.00", "$1.12"]);
    assert.deepEqual([0.595391, 0.01, 1.1216].map(centsSpoken), ["60 cents", "1 cent", "$1.12"]);
    assert.deepEqual([0.144153, 0.0004, 0, 1.1216].map(tenths), ["14.4¢", "under 0.1¢", "0.0¢", "112.2¢"]);
  });

  it("a ticket's return in dollars and cents, from cents", () => {
    assert.deepEqual([0, 5, 44, 113, 200].map(inDollars), ["$0.00", "$0.05", "$0.44", "$1.13", "$2.00"]);
  });

  it("large amounts in words, by the rounded number", () => {
    assert.deepEqual(
      [80_000, 999_499, 999_500, 9_542_209.75, 451_550_961.34, 999_499_999, 999_500_000, 1_214_046_093].map(money),
      ["$80,000", "$999,499", "$1 million", "$9.5 million", "$452 million", "$999 million", "$1 billion", "$1.21 billion"],
    );
    assert.equal(money(39_080_389.75), "$39.1 million");
    assert.deepEqual([45_000_000, 1_234_567, 2_000_000_000].map(count), ["45 million", "1.2 million", "2 billion"]);
    assert.equal(between(34_200_000, 62_600_000), "34 and 63 million");
    assert.equal(between(890_000, 1_600_000), "890,000 and 1.6 million");
    assert.equal(inMillions(15_067_000), "15.07");
  });

  it("the jackpot said back exactly", () => {
    assert.deepEqual([1_000_000_000, 1_230_000_000, 500_000_000, 1_500_000, 1_234_567_890, 1_000_001].map(exactly), [
      "$1 billion", "$1.23 billion", "$500 million", "$1.5 million", "$1,234,567,890", "$1,000,001",
    ]);
  });

  it("never rounds a chance to none, or to certain", () => {
    assert.deepEqual([0, 0.0001, 0.142731, 0.999, 1].map(percent), ["0%", "under 1%", "14%", "over 99%", "100%"]);
  });

  it("dates as the contract gives them, in any timezone", () => {
    assert.equal(dayText("2026-12-30"), "December 30, 2026");
    assert.equal(monthText("2025-01-01"), "January 2025");
    assert.equal(dateText("2027-01-02"), "Saturday, January 2");
  });

  it("a moment's day, in the visitor's own", () => {
    assert.equal(shortDayText("2027-01-02T12:00:00Z"), "Jan 2");
  });
});

describe("the worked example", () => {
  const { rules, value, curve, alone, payout } = example;

  it("is the contract's answers to the default choices", () => {
    const ajv = new Ajv2020({ strict: true });
    addFormats.default(ajv, ["date"]);
    ajv.addSchema(contract, "contract.json");
    for (const [shape, answer] of [["Game", rules], ["Value", value], ["Curve", curve], ["Curve", alone], ["Payout", payout]] as const) {
      assert.ok(ajv.validate(`contract.json#/$defs/${shape}`, answer), `${shape}: ${ajv.errorsText()}`);
    }
    assert.deepEqual([value.game, value.jackpot, value.rate, value.filing, value.tickets_from], [DEFAULTS.game, DEFAULTS.jackpot, DEFAULTS.rate, DEFAULTS.filing, "estimated"]);
    assert.deepEqual([curve.points.length, curve.points[0]!.jackpot, curve.points.at(-1)!.jackpot], [CURVE.points, CURVE.min, CURVE.max]);
    assert.equal(alone.points.length, CURVE.points);
    assert.equal(payout.jackpot, DEFAULTS.jackpot);
  });

  it("says what ADR 0026 says it does", () => {
    assert.equal(cents(value.total.per_dollar_after_tax), "60¢");
    assert.equal(backWords(value), "back, on average, for every $1 spent, after federal tax");
    assert.equal(settledWords(value), "60 cents back for every $1 at a $1 billion Powerball jackpot; 14% chance of sharing.");
    assert.equal(ticketsWords(value).number, "About 45 million, our estimate");
    assert.match(ticketsWords(value).note!, /between 34 and 63 million: 8 draws in 10 .* few draws, so it can be further off\.$/);
    assert.equal(whyAbove(value, curve), null);
    assert.equal(multiplierWords(rules, value), null);
    assert.match(payoutWords(payout), /^The two are worth about the same today because/);
  });
});

describe("a card", () => {
  const { value } = example;
  const AT = Date.parse("2027-01-01T18:00:00Z");
  const game = (of: Partial<CurrentGame>): CurrentGame => ({
    game: "powerball",
    name: "Powerball",
    price: 2,
    prizes_apply: value.prizes_apply,
    tax_year: value.tax_year,
    tickets: value.tickets,
    jackpot: 234_000_000,
    cash: 101_000_000,
    draw_date: "2027-01-02",
    closes_at: "2027-01-03T03:00:00Z",
    as_of: "2027-01-01T10:00:00Z",
    small: value.set_prizes,
    jackpot_part: value.total,
    total: value.total,
    ...of,
  });
  const powerball = game({});
  const mega = game({ game: "mega-millions", name: "Mega Millions", price: 5, as_of: "2027-01-01T10:00:05Z" });
  const ago = (hours: number) => new Date(AT - hours * 3_600_000).toISOString();

  it("is made here in the contract's shape", () => {
    const ajv = new Ajv2020({ strict: true });
    addFormats.default(ajv, ["date", "date-time"]);
    ajv.addSchema(contract, "contract.json");
    const current: Current = { source: "California Lottery", games: [mega, powerball] };
    assert.ok(ajv.validate("contract.json#/$defs/Current", current), ajv.errorsText());
  });

  it("comes in the calculator's order of games, one it doesn't know last", () => {
    const other = game({ game: "a-new-game" });
    assert.deepEqual(inOrder({ source: "x", games: [other, mega, powerball] }).map((g) => g.game), ["powerball", "mega-millions", "a-new-game"]);
  });

  it("links to the calculator with its jackpot and its cash value", () => {
    assert.equal(lotteryHref(choicesOf(powerball)), "/lottery?jackpot=234000000&cash=101000000");
    const address = lotteryHref(choicesOf(mega));
    assert.equal(address, "/lottery?game=mega-millions&jackpot=234000000&cash=101000000");
    assert.deepEqual(readChoices(query(address)), { choices: choicesOf(mega), unknown: [], follows: false });
  });

  it("shows parts that add up to the total shown", () => {
    const back = (after_tax: number) => ({ ...value.total, after_tax });
    const parts = partsOf(game({ small: back(0.2849), jackpot_part: back(0.1449), total: back(0.4298) }));
    assert.deepEqual(parts, { total: 43, small: 28, jackpot: 15 });
  });

  it("is closed from the moment its sales are", () => {
    const closes = Date.parse(powerball.closes_at);
    assert.deepEqual([closes - 1, closes, closes + 1].map((at) => closed(powerball, at)), [false, true, true]);
  });

  it("is old past 36 hours, and says which", () => {
    const old = (pb: number, mm: number) => oldWords([{ ...powerball, as_of: ago(pb) }, { ...mega, as_of: ago(mm) }], AT);
    assert.equal(old(36, 8), null);
    assert.equal(old(36.5, 36.6), "These jackpots were read 36 hours ago, and may have changed since.");
    assert.equal(old(71.9, 80), "These jackpots were read 3 days ago, and may have changed since.");
    assert.equal(old(8, 50), "The Mega Millions jackpot was read 50 hours ago, and may have changed since.");
    assert.equal(oldWords([{ ...powerball, as_of: ago(50) }], AT), "The Powerball jackpot was read 50 hours ago, and may have changed since.");
    assert.equal(oldWords([], AT), null);
  });

  it("goes by the jackpot read first", () => {
    assert.equal(readAt([mega, powerball]), powerball.as_of);
    assert.equal(readAt([]), null);
  });

  it("gives the calculator its start, a game with none the default", () => {
    assert.deepEqual(startAt([mega, powerball], "powerball"), { jackpot: 234_000_000, cash: 101_000_000 });
    assert.deepEqual(startAt([powerball], "mega-millions"), { jackpot: DEFAULTS.jackpot, cash: null });
    // At it only with its own game and cash value, or the answer is another.
    const c = choicesOf(powerball);
    assert.deepEqual([c, { ...c, cash: null }, { ...c, game: "mega-millions" }, { ...c, rate: 3 }].map((x) => isAt(powerball, x)), [true, false, false, true]);
  });

  it("is called today's only while it is", () => {
    const at = (of: Partial<CurrentGame>) => [nowWords(game(of), AT), startWords(game(of), choicesOf(game(of)), AT, true, false)];
    assert.deepEqual(at({}), ["Today's jackpot: $234 million", "It starts at today's jackpot."]);
    const closes_at = "2027-01-01T18:00:00Z";
    assert.deepEqual(at({ closes_at }), ["Latest jackpot: $234 million", "It starts at the latest jackpot: the next isn't in yet."]);
    assert.deepEqual(at({ as_of: ago(36) })[0], "Today's jackpot: $234 million");
    assert.deepEqual(at({ as_of: ago(50) }), ["Latest jackpot: $234 million", "It starts at the latest jackpot we have, read 50 hours ago."]);
    assert.match(at({ as_of: ago(100), closes_at })[1]!, /read 4 days ago\.$/);
    const answer = { ...value, jackpot: 234_000_000, cash: 101_000_000 };
    const which = (of: Partial<CurrentGame>, v = answer) => whichWord(game(of), v, AT);
    assert.deepEqual([which({}), which({ closes_at }), which({ as_of: ago(50) }), whichWord(null, answer, AT)], ["today's", "the latest", "the latest", "a"]);
    assert.deepEqual([which({}, { ...answer, cash: 105_000_000 }), which({}, { ...answer, jackpot: 235_000_000 })], ["a", "a"], "another cash value or jackpot");
  });

  it("missing, the calculator says why it starts at $1 billion, while it's there", () => {
    const none = "There's no current one, so it starts at $1 billion.";
    const missed = "Today's didn't come in time, so it starts at $1 billion.";
    assert.equal(startWords(null, DEFAULTS, AT, true, false), none);
    assert.equal(startWords(null, DEFAULTS, AT, true, true), missed);
    assert.equal(startWords(powerball, DEFAULTS, AT, true, true), missed, "it came after all, for the cards");
    // A game's that has none, chosen from one that has.
    assert.equal(startWords(null, { ...DEFAULTS, game: "mega-millions" }, AT, false, false), none);
    assert.equal(startWords(powerball, DEFAULTS, AT, false, false), null, "$1 billion is the visitor's choice");
    assert.equal(startWords(null, { ...DEFAULTS, jackpot: 500_000_000 }, AT, false, false), null);
  });
});

describe("the curve", () => {
  const { value, curve, alone } = example;
  const s = scale([...curve.points, ...alone.points].map((p) => p.per_dollar_after_tax));

  it("goes to $1.25 in quarters, or higher in halves", () => {
    assert.deepEqual(s, { top: 1.25, step: 0.25 });
    assert.deepEqual(steps(s), [1.25, 1, 0.75, 0.5, 0.25]);
    assert.deepEqual(scale([1.3]), { top: 1.5, step: 0.5 });
    assert.ok(steps(scale([3.2])).includes(1), "the $1 line has a step");
    assert.deepEqual([y(s, 1.25), y(s, 1), y(s, 0)], [0, 250, 1250]);
  });

  it("draws each point, solid as far as the estimate's draws and dashed past them", () => {
    const d = lines(s, curve, alone);
    const points = (path: string) => path.replace(/^M|Z$/g, "").split("L").map((p) => p.split(" ").map(Number));
    assert.equal(points(d.alone).length, 100);
    assert.deepEqual(points(d.alone)[0], [60, y(s, alone.points[0]!.per_dollar_after_tax)]);
    assert.equal(points(d.gap).length, 200);
    const [known, beyond] = [points(d.known), points(d.beyond)];
    assert.equal(known.at(-1)![0], x(curve.fitted_jackpot_max!));
    assert.deepEqual(beyond[0], known.at(-1), "the two parts meet");
    assert.equal(known.length + beyond.length, 101);
    assert.equal(lines(s, { ...curve, fitted_jackpot_max: CURVE.max }, alone).beyond, "");
  });

  it("is said in a sentence, computed from the answers", () => {
    const said = curveLabel(curve, alone);
    assert.match(said, /rises from 17¢ at \$60 million to 79¢ near \$1\.84 billion, then falls\. If no one else played, it would pass \$1 at \$1\.76 billion\./);
    const rich = copy(curve);
    rich.points.forEach((p) => (p.per_dollar_after_tax *= 1.3));
    rich.break_even_after_tax = 1_600_000_000;
    assert.match(curveLabel(rich, alone), /to \$1\.03 near \$1\.84 billion, then falls, and passes \$1 at \$1\.6 billion\./);
    assert.match(caption(rich, alone).join(" "), /a play pays back what it costs from \$1\.6 billion\./);
  });

  it("has a caption with the peak, the break-evens, and why a part is dashed", () => {
    const said = caption(curve, alone).join(" ");
    assert.match(said, /it peaks at 79¢, near \$1\.84 billion: no jackpot up to \$2\.04 billion, the largest so far, pays back/);
    assert.match(said, /If no one else played, that would take \$1\.76 billion\./);
    assert.match(said, /Dashed: past \$1\.8 billion/);
    assert.match(said, /Before tax, it would pay back from \$1\.21 billion\./);
    const never = { ...copy(curve), break_even_before_tax: undefined };
    const none = { ...copy(alone), break_even_after_tax: undefined };
    assert.match(caption(never, none).join(" "), /None would even if no one else played\..*none in this range pays back either\./);
  });

  it("finds the point under a finger, and the value between two", () => {
    assert.equal(nearest(curve, -0.2), 0);
    assert.equal(nearest(curve, 0.5), curve.points.findIndex((p) => p.jackpot === 1_020_000_000));
    assert.equal(nearest(curve, 1.5), 99);
    assert.deepEqual(at(curve, 60_000_000), curve.points[0]);
    assert.equal(at(curve, 2_040_000_000), curve.points[99]);
    const [a, b] = [at(curve, 100_000_000)!, at(curve, 120_000_000)!];
    const mid = at(curve, 110_000_000)!;
    assert.ok(Math.abs(mid.per_dollar_after_tax - (a.per_dollar_after_tax + b.per_dollar_after_tax) / 2) < 1e-12);
    assert.equal(at(curve, 59_999_999), null);
    assert.equal(at(curve, 2_040_000_001), null);
    assert.equal(peak(curve).point.jackpot, 1_840_000_000);
    assert.equal(peak(alone).falls, false);
  });

  it("says the chosen jackpot's values, or the pointed one's, or why there are none", () => {
    assert.deepEqual(readout(value, curve, alone, null), { at: "$1 billion", says: "60¢ back with other people playing, 63¢ if no one else played." });
    assert.deepEqual(readout(value, curve, alone, 97), { at: "$2 billion", says: "79¢ back with other people playing, $1.12 if no one else played." });
    assert.match(readout({ ...value, tickets_from: "given" }, curve, alone, null).says, /with the other tickets you gave,/);
    assert.match(readout({ ...value, cash: 430_000_000, cash_from: "given" }, curve, alone, null).says, /^60¢ back with a cash value of \$430 million, 63¢/);
    assert.match(readout({ ...value, jackpot: 5_000_000_000 }, curve, alone, null).says, /^not on the curve, since no jackpot has been that large\./);
    assert.match(readout({ ...value, jackpot: 20_000_000 }, curve, alone, null).says, /^not on the curve, which starts at \$60 million\.$/);
  });
});

describe("a return above $1", () => {
  const { curve } = example;
  const rich = (v: Partial<Value>): Value => ({
    ...example.value,
    jackpot: 2_000_000_000,
    ...v,
    total: { ...example.value.total, per_dollar_before_tax: 1.8, per_dollar_after_tax: 1.1216 },
  });

  it("says it's more than it costs, which choice did it, and the estimate's instead", () => {
    const none = rich({ tickets: 0, tickets_from: "given" });
    assert.match(backWords(none), /: more than it costs$/);
    assert.match(whyAbove(none, curve)!, /^That's with no one else playing\. With the \d+ million other tickets we'd estimate, it's 79¢\.$/);
    assert.equal(ticketsWords(none).number, "None: no one else playing, as you chose");
    assert.match(whyAbove(rich({ tickets: 1_000_000, tickets_from: "given" }), curve)!, /^That's with only 1 million other tickets\./);
    assert.match(whyAbove(rich({ cash: 1_900_000_000, cash_from: "given" }), curve)!, /^That's with a cash value of \$1\.9 billion\. With the cash value worked out at 5% a year, it's 79¢\.$/);
    assert.match(whyAbove(rich({}), { ...curve, rate: 2 })!, /^That's at 2% a year, which makes the cash value \d+% of the jackpot\./);
    // More tickets than estimated can't be what did it: the rate is.
    assert.match(whyAbove(rich({ tickets: 400_000_000, tickets_from: "given" }), { ...curve, rate: 2 })!, /^That's at 2% a year/);
  });

  it("goes by the cents shown, so $1.00 isn't more than it costs", () => {
    const even = { ...rich({ tickets: 0, tickets_from: "given" }), total: { ...example.value.total, per_dollar_before_tax: 1.5, per_dollar_after_tax: 1.004 } };
    assert.match(backWords(even), /: about what it costs$/);
    assert.equal(whyAbove(even, curve), null);
  });
});

describe("the other words", () => {
  it("say how Power Play multiplies the prizes, by the values the jackpot allows", () => {
    const v = { ...example.value, option: "power-play" as const };
    assert.match(multiplierWords(example.rules, v)!, /^Power Play multiplies each prize below the jackpot by 2 to 5, and makes the prize for 5 white numbers \$2 million\./);
    assert.match(multiplierWords(example.rules, { ...v, jackpot: 150_000_000 })!, /by 2 to 10,/);
  });

  it("give the equal rate only for a given cash value", () => {
    assert.match(payoutWords({ ...example.payout, cash_from: "given", equal_rate: 5.6429 }), /at 5\.6% a year/);
    assert.match(payoutWords({ ...example.payout, cash_from: "given" }), /^At no rate/);
  });

  it("name what an address had that isn't a choice", () => {
    assert.equal(unknownWords(["cash"]), "The link's cash value isn't a choice here, so the default is used.");
    assert.equal(unknownWords(["game", "jackpot", "rate"]), "The link's game, jackpot, and interest rate aren't choices here, so the defaults are used.");
  });

  it("name a failure, and the numbers that stay", () => {
    for (const f of [0, 400, 404, 429, 500, 502, 503, "unreadable"] as const) assert.match(failureWords(f), /^The lottery calculator .*\.$/);
    assert.equal(stillWords(example.value, true, DEFAULTS), "The numbers here are a worked example: Powerball at a $1 billion jackpot.");
    assert.equal(stillWords(example.value, false, { ...DEFAULTS, jackpot: 2_000_000_000 }), "These are still the numbers for Powerball at a $1 billion jackpot.");
    assert.match(stillWords(example.value, false, DEFAULTS), /from before that change\.$/);
  });
});
