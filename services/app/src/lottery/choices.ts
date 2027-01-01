// The lottery calculator's choices (ADR 0026, sections 2 and 7): what the
// screen's address holds, in the contract's names and units, such as
// /lottery?game=mega-millions&jackpot=1500000000; what's typed, parsed to
// whole dollars and never passed on; and the requests a change needs, to GET
// /api/lottery/games/{game}. The visitor's other income is no part of
// Choices, so no address built here can hold it. Imports nothing, so Node's
// tests run it as it is.

export interface GameChoice {
  id: string;
  name: string;
  special: string; // the special number's name
  // The option a play can buy, for reading an address before the rules'
  // answer comes. The checkbox itself comes from that answer.
  option: string | null;
}

export const GAMES: readonly GameChoice[] = [
  { id: "powerball", name: "Powerball", special: "Powerball", option: "power-play" },
  { id: "mega-millions", name: "Mega Millions", special: "Mega Ball", option: null },
];
export const gameOf = (id: string): GameChoice => GAMES.find((g) => g.id === id) ?? GAMES[0]!;

export const JACKPOTS: readonly number[] = [500_000_000, 1_000_000_000, 1_500_000_000, 2_000_000_000];
export const RATES: readonly number[] = [2, 3, 4, 5, 6, 7, 8];
export const FILINGS = [
  { id: "single", label: "Single" },
  { id: "joint", label: "Married, filing jointly" },
] as const;
export type Filing = (typeof FILINGS)[number]["id"];

// The curve's range, which no choice changes: to the largest jackpot so far,
// $2.04 billion, in steps of $20 million.
export const CURVE = { min: 60_000_000, max: 2_040_000_000, points: 100 } as const;

// The contract's range of each number a visitor can type (test/lottery.test.ts
// compares them). A cash value is also at most the jackpot.
export const LIMITS = {
  jackpot: { min: 1_000_000, max: 10_000_000_000 },
  tickets: { min: 0, max: 2_000_000_000 },
  cash: { min: 1, max: 10_000_000_000 },
  income: { min: 0, max: 10_000_000 },
} as const;

export interface Choices {
  game: string;
  jackpot: number;
  tickets: number | null; // null: the estimate
  option: string | null;
  cash: number | null; // null: worked out at the rate
  rate: number;
  filing: Filing;
}

// A jackpot, and the cash value that goes with it.
export type Start = Pick<Choices, "jackpot" | "cash">;
// The ones picked; the others are typed.
export type Chosen = Partial<Pick<Choices, "game" | "option" | "rate" | "filing"> & Start>;

// The jackpot is the start when no current one is known (section 2).
export const DEFAULTS: Choices = {
  game: "powerball",
  jackpot: 1_000_000_000,
  tickets: null,
  option: null,
  cash: null,
  rate: 5,
  filing: "single",
};

// --- The address --------------------------------------------------------------

const NAMES = ["game", "jackpot", "tickets", "option", "cash", "rate", "filing"] as const;
export type Name = (typeof NAMES)[number];

// The address's choices. A value that isn't one falls back to its default,
// and is named in `unknown`, so the screen can say so. An address that gives
// no jackpot `follows` the game's current one, with its cash value: `start`.
export function readChoices(
  query: Record<string, string | undefined>,
  start: (game: string) => Start = () => DEFAULTS,
): { choices: Choices; unknown: Name[]; follows: boolean } {
  const unknown: Name[] = [];
  const choices: Choices = { ...DEFAULTS };
  const read = <N extends Name>(name: N, value: (text: string) => Choices[N] | undefined) => {
    const text = query[name];
    if (text === undefined || text === "") return;
    const v = value(text);
    if (v === undefined) unknown.push(name);
    else choices[name] = v;
  };
  const whole = (name: "jackpot" | "tickets" | "cash", most: number) => (text: string) => {
    const n = /^(?:0|[1-9]\d{0,14})$/.test(text) ? Number(text) : NaN;
    return n >= LIMITS[name].min && n <= most ? n : undefined;
  };
  read("game", (text) => GAMES.find((g) => g.id === text)?.id);
  read("jackpot", whole("jackpot", LIMITS.jackpot.max));
  const follows = !query.jackpot || unknown.includes("jackpot");
  if (follows) ({ jackpot: choices.jackpot, cash: choices.cash } = start(choices.game));
  read("tickets", whole("tickets", LIMITS.tickets.max));
  read("option", (text) => (text === gameOf(choices.game).option ? text : undefined));
  // A cash value is its jackpot's, so without one it means nothing.
  read("cash", follows ? () => undefined : whole("cash", choices.jackpot));
  read("rate", (text) => RATES.find((r) => String(r) === text));
  read("filing", (text) => FILINGS.find((f) => f.id === text)?.id);
  return { choices, unknown, follows };
}

// The screen's address for these choices, defaults left out, but for the
// jackpot: what the page starts at changes by the day, so a link that left it
// out would show another one tomorrow. One that `follows` leaves it out, with
// its cash value. The only function that builds an address.
export function lotteryHref(c: Choices, follows = false): string {
  const q = query(c, follows ? NAMES.filter((n) => n !== "jackpot" && n !== "cash") : NAMES);
  return q ? `/lottery?${q}` : "/lottery";
}

function query(c: Choices, names: readonly Name[]): string {
  const q = new URLSearchParams();
  for (const name of names) {
    const v = c[name];
    if (v !== null && (v !== DEFAULTS[name] || name === "jackpot")) q.set(name, String(v));
  }
  return q.toString();
}

// --- What's typed -------------------------------------------------------------

export type Field = keyof typeof LIMITS;
export type Texts = Record<Field, string>;
export type Problems = Partial<Record<Field, string>>;
export type Typed = { ok: true; value: number | null } | { ok: false; problem: string };

const MILLION_DIGITS = 6;
const FIELDS: Record<Field, { millions: boolean; range: string }> = {
  jackpot: { millions: true, range: "Between 1 and 10,000 million." },
  tickets: { millions: true, range: "Between 0 and 2,000 million." },
  cash: { millions: true, range: "More than 0, and no more than the jackpot." },
  income: { millions: false, range: "Between $0 and $10,000,000." },
};

// Commas only where thousands go, so "1,5" is refused, not read as 15.
const NUMBER = /^(\d+|\d{1,3}(?:,\d{3})+)?(?:\.(\d*))?$/;

// A field's text as a whole number of dollars, or of tickets: digit by digit,
// with no rounding. Empty is null: no number given.
export function readTyped(field: Field, text: string): Typed {
  const { millions, range } = FIELDS[field];
  const t = text.trim().replace(/^\$\s*/, "");
  if (t === "") return field === "jackpot" ? { ok: false, problem: `Type a jackpot. ${range}` } : { ok: true, value: null };
  const m = NUMBER.exec(t);
  const whole = m?.[1]?.replaceAll(",", "") ?? "";
  const part = (m?.[2] ?? "").replace(/0+$/, "");
  if (!m || (whole === "" && !m[2])) return { ok: false, problem: `Type a number, such as ${millions ? "1,000 or 1.5" : "80,000"}.` };
  if (part.length > (millions ? MILLION_DIGITS : 0)) {
    return { ok: false, problem: millions ? "No more than 6 digits after the point." : "Whole dollars only." };
  }
  const value = Number(whole + (millions ? part.padEnd(MILLION_DIGITS, "0") : ""));
  const { min, max } = LIMITS[field];
  return value >= min && value <= max ? { ok: true, value } : { ok: false, problem: range };
}

// The text that reads back as this value.
export function showTyped(field: Field, value: number | null): string {
  if (value === null) return "";
  if (!FIELDS[field].millions) return value.toLocaleString("en-US");
  const part = String(value % 1e6).padStart(MILLION_DIGITS, "0").replace(/0+$/, "");
  return Math.floor(value / 1e6).toLocaleString("en-US") + (part && `.${part}`);
}

// No income: it isn't one of the address's choices.
export function textsOf(c: Choices): Omit<Texts, "income"> {
  return { jackpot: showTyped("jackpot", c.jackpot), tickets: showTyped("tickets", c.tickets), cash: showTyped("cash", c.cash) };
}

// The choices once what's typed is taken in. A refused field keeps the value
// it had, and says why, so nothing is asked for on its account. A cash value
// goes with its jackpot, whoever gave it: left in place under another one, it
// would make the answer wrong. So `texts` may come back with its field empty.
export function settle(texts: Texts, was: Choices, income: number): { choices: Choices; income: number; problems: Problems; texts: Texts } {
  const problems: Problems = {};
  const take = <T extends number | null>(field: Field, had: T): T => {
    const r = readTyped(field, texts[field]);
    if (r.ok) return r.value as T;
    problems[field] = r.problem;
    return had;
  };
  const jackpot = take("jackpot", was.jackpot);
  const typed = take("cash", was.cash);
  const went = jackpot !== was.jackpot && typed !== null && typed === was.cash;
  let cash = went ? null : typed;
  if (cash !== null && cash > jackpot) {
    problems.cash = FIELDS.cash.range;
    cash = jackpot === was.jackpot ? was.cash : null;
  }
  return {
    choices: { ...was, jackpot, cash, tickets: take("tickets", was.tickets) },
    income: take("income", income) ?? 0,
    problems,
    texts: went && !problems.cash ? { ...texts, cash: "" } : texts,
  };
}

// --- The requests -------------------------------------------------------------

export const PARTS = ["rules", "value", "curve", "alone", "payout"] as const;
export type Part = (typeof PARTS)[number];
export type Paths = Record<Part, string>;

// The five requests for these choices. The curve is always the estimate's,
// whatever tickets or cash value is given, and once more with no other ticket
// (`alone`). The gateway forwards /api/lottery/... as it is.
export function requests(c: Choices, income: number): Paths {
  const base = `/api/lottery/games/${c.game}`;
  const path = (route: string, first: string, names: readonly Name[]) =>
    `${base}/${route}?${[first, query(c, names), income ? `income=${income}` : ""].filter(Boolean).join("&")}`;
  const jackpot = `jackpot=${c.jackpot}`;
  const range = `min_jackpot=${CURVE.min}&max_jackpot=${CURVE.max}&points=${CURVE.points}`;
  return {
    rules: base,
    value: path("value", jackpot, ["tickets", "option", "cash", "rate", "filing"]),
    curve: path("curve", range, ["option", "rate", "filing"]),
    alone: path("curve", `${range}&tickets=0`, ["option", "rate", "filing"]),
    payout: path("payout", jackpot, ["cash", "rate", "filing"]),
  };
}

// Only what a change touches: the requests that differ from those already
// answered.
export const changed = (from: Paths | null, to: Paths): Part[] => PARTS.filter((p) => from?.[p] !== to[p]);
