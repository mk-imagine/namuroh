// What the lottery calculator says about an answer (ADR 0026, sections 4 to
// 6), as text. Node's tests run it as it is.
import type { Curve, Game, Payout, Value } from "../contract/lottery";
import { DEFAULTS, type Name } from "./choices.ts";
import { between, cents, centsSpoken, count, money, percent } from "./format.ts";
import { at } from "./plot.ts";

// ADR 0025, section 7, word for word; and ADR 0026, section 5, whose number
// and wording are the Office of Problem Gambling's (services/lottery/README.md).
export const NOTICE =
  "For demonstration and entertainment purposes only. Not financial, tax or legal advice. Not affiliated with, endorsed by or connected to any lottery; their official rules and results control. Prizes shown are the national fixed amounts: California pays prize tiers 2–9 from a pool, so its prizes differ, and doesn't sell Power Play. Taxes are estimates of 2026 federal income tax only; California doesn't tax California Lottery prizes. Ticket numbers and saved choices are not considered secure in any way.";
export const HELPLINE = {
  before: "If gambling is a problem for you or someone you know, free and confidential help is available: call ",
  number: "1-800-GAMBLER",
  href: "tel:+18004262537",
  after: ", or text SUPPORT to 53342 (California's Office of Problem Gambling).",
} as const;

// By the cents shown, so the words never disagree with the number.
const shownCents = (v: Value) => Math.round(v.total.per_dollar_after_tax * 100);

export function backWords(v: Value): string {
  const more = shownCents(v) - 100;
  const words = "back, on average, for every $1 spent, after federal tax";
  return more > 0 ? `${words}: more than it costs` : more === 0 ? `${words}: about what it costs` : words;
}

// The other tickets: the number, and where it comes from.
export function ticketsWords(v: Value): { number: string; note: string | null } {
  if (v.tickets_from === "given") {
    return v.tickets === 0 ? { number: "None: no one else playing, as you chose", note: null } : { number: `${count(v.tickets)}, the number you gave`, note: null };
  }
  if (v.tickets_from === "none" || v.tickets_low === undefined || v.tickets_high === undefined) {
    return { number: "None counted: there's no estimate for this game", note: null };
  }
  const few = v.jackpot >= 1e9 ? " At $1 billion and up there have been few draws, so it can be further off." : "";
  return {
    number: `About ${count(v.tickets)}, our estimate`,
    note: `No lottery publishes the number. It's likely between ${between(v.tickets_low, v.tickets_high)}: 8 draws in 10 have been that close to the estimate.${few}`,
  };
}

// A return above $1: which choice did it, and what the estimate gives
// instead. The curve is always the estimate's, at the same rate and taxes.
export function whyAbove(v: Value, curve: Curve): string | null {
  if (shownCents(v) <= 100) return null;
  const usual = at(curve, v.jackpot);
  const instead = (from: string) => (usual ? ` ${from}, it's ${cents(usual.per_dollar_after_tax)}.` : "");
  const worked = `the cash value worked out at ${curve.rate}% a year`;
  // Fewer than the estimate's, or they didn't do it.
  if (v.tickets_from === "given" && !(usual && v.tickets >= usual.tickets)) {
    const who = v.tickets === 0 ? "no one else playing" : `only ${count(v.tickets)} other tickets`;
    return `That's with ${who}.${instead(`With the ${count(usual?.tickets ?? 0)} other tickets we'd estimate${v.cash_from === "given" ? `, and ${worked}` : ""}`)}`;
  }
  if (v.cash_from === "given") return `That's with the cash value you gave, ${money(v.cash)}.${instead(`With ${worked}`)}`;
  if (curve.rate < DEFAULTS.rate) {
    return `That's at ${curve.rate}% a year, which makes the cash value ${percent(v.cash / v.jackpot)} of the jackpot. The lotteries' own were 41 to 42% of it on December 30, 2026.`;
  }
  return null;
}

// How the prizes are multiplied, when they are: the tiers' table shows them
// before it, and their returns after.
export function multiplierWords(rules: Game, v: Value): string | null {
  const o = rules.options.find((o) => (v.option === undefined ? o.included : o.option === v.option));
  if (!o) return null;
  const values = o.values.filter((x) => !x.conditional || v.jackpot <= (o.ten_x_max_jackpot ?? 0)).map((x) => x.multiplier);
  const range = `${Math.min(...values)} to ${Math.max(...values)}`;
  const match5 = o.match5_prize === undefined ? "" : `, and makes the prize for 5 white numbers ${money(o.match5_prize)}`;
  const who = o.included ? "Every play has a multiplier, which" : optionName(o.option);
  return `${who} multiplies each prize below the jackpot by ${range}${match5}. The last column counts it.`;
}

const OPTION_NAMES: Record<string, string> = { "power-play": "Power Play", megaplier: "Megaplier" };
export const optionName = (id: string): string => OPTION_NAMES[id] ?? id;
export const SOLD_WORDS: Record<Game["options"][number]["sold_in_california"], string> = {
  yes: "Sold in California.",
  no: "Not sold in California.",
  "not confirmed": "Not confirmed as sold in California.",
};

// Cash against the payments: with a computed cash value the two always tie.
export function payoutWords(p: Payout): string {
  if (p.cash_from === "computed") {
    return `The two are worth about the same today because we worked the cash value out at the same ${p.rate}%. To compare them for a real draw, type its cash value under “More choices”.`;
  }
  if (p.equal_rate === undefined) return "At no rate from 0 to 30% a year are the two worth the same after tax.";
  return `With the cash value you gave, the two are worth the same after tax at ${p.equal_rate.toFixed(1)}% a year. If your money would earn more than that, the cash is worth more.`;
}

// --- The states ---------------------------------------------------------------

// The live region's sentence, once an answer settles.
export const settledWords = (v: Value): string =>
  `${centsSpoken(v.total.per_dollar_after_tax)} back for every $1 at a ${money(v.jackpot)} ${v.name} jackpot; ${percent(v.shared_chance)} chance of sharing.`;

const NAMES: Record<Name, string> = {
  game: "game",
  jackpot: "jackpot",
  tickets: "number of other tickets",
  option: "option",
  cash: "cash value",
  rate: "interest rate",
  filing: "tax filing",
};
const LIST = new Intl.ListFormat("en-US", { style: "long", type: "conjunction" });

// What an address had that isn't a choice.
export function unknownWords(names: readonly Name[]): string {
  const list = LIST.format(names.map((n) => NAMES[n]));
  return `The link's ${list} ${names.length === 1 ? "isn't a choice here, so the default is" : "aren't choices here, so the defaults are"} used.`;
}

// Why there's no answer: its status, 0 when nothing came, or an answer whose
// body isn't JSON.
export type Failure = number | "unreadable";

export function failureWords(f: Failure): string {
  if (f === "unreadable") return "The lottery calculator sent an answer this page can't use.";
  if (f === 0) return "The lottery calculator didn't answer: the site may be unreachable, or the connection is down.";
  if (f === 400) return "The lottery calculator refused these choices (400).";
  if (f === 429) return "The lottery calculator got too many requests (429): wait a minute.";
  if (f === 503 || f === 502) return `The lottery calculator isn't answering (${f}).`;
  return `The lottery calculator answered ${f}.`;
}

// Which numbers stay on the page: the example's, or the last good ones.
export function stillWords(v: Value, example: boolean, wanted: { game: string; jackpot: number }): string {
  const at = `${v.name} at a ${money(v.jackpot)} jackpot`;
  if (example) return `The numbers here are a worked example: ${at}.`;
  return wanted.game === v.game && wanted.jackpot === v.jackpot ? `These are still the numbers for ${at}, from before that change.` : `These are still the numbers for ${at}.`;
}
