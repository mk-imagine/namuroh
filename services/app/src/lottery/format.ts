// How the lottery calculator writes its numbers (ADR 0026, section 4): a
// return in cents under a dollar, a large amount in words. Imports nothing,
// so Node's tests run it as it is.

const whole = (n: number) => Math.round(n).toLocaleString("en-US");
// Up to `digits` decimals, none of them a trailing zero.
const short = (n: number, digits: number) => n.toLocaleString("en-US", { maximumFractionDigits: digits });

// What a dollar gives back: "60¢", "$1.12".
export function cents(dollars: number): string {
  const c = Math.round(dollars * 100);
  return c < 100 ? `${c}¢` : `$${(c / 100).toFixed(2)}`;
}
// The same for a screen reader's sentence: "60 cents".
export const centsSpoken = (dollars: number): string => cents(dollars).replace(/^1¢$/, "1 cent").replace("¢", " cents");

// What a ticket gives back, given in cents, beside its price: "$0.44".
export const inDollars = (cents: number): string => `$${(cents / 100).toFixed(2)}`;

// A part of a dollar, to a tenth of a cent: "14.4¢".
export function tenths(dollars: number): string {
  const t = dollars * 100;
  return t > 0 && t < 0.05 ? "under 0.1¢" : `${t.toFixed(1)}¢`;
}

// In millions or billions, by what the rounded number is, so $999,999,999 is
// $1 billion, not $1,000 million. Under `tenthsTo` million, to a tenth.
function large(n: number, tenthsTo: number): string {
  if (n < 999_500) return whole(n);
  const millions = n / 1e6;
  if (millions >= 999.5) return `${short(n / 1e9, 2)} billion`;
  return `${short(millions, millions < tenthsTo ? 1 : 0)} million`;
}

export const money = (dollars: number): string => `$${large(dollars, 99.95)}`;
export const count = (n: number): string => large(n, 9.95);
export const dollars = (n: number): string => `$${whole(n)}`;

// An amount said back exactly: "$1.5 billion", or "$1,234,567,890" where the
// words would round it.
export function exactly(n: number): string {
  if (n >= 1e9 && n % 1e7 === 0) return `$${short(n / 1e9, 2)} billion`;
  if (n >= 1e6 && n < 1e9 && n % 1e5 === 0) return `$${short(n / 1e6, 1)} million`;
  return dollars(n);
}

// "34 and 63 million", the unit once when it's the same.
export function between(low: number, high: number): string {
  const [a, b] = [count(low), count(high)];
  const unit = / \w+$/.exec(b)?.[0];
  return `${unit && a.endsWith(unit) ? a.slice(0, -unit.length) : a} and ${b}`;
}

export function percent(share: number): string {
  if (share > 0 && share < 0.005) return "under 1%";
  if (share < 1 && share >= 0.995) return "over 99%";
  return `${Math.round(share * 100)}%`;
}

export const odds = (oneIn: number): string => whole(oneIn);

// A column of large amounts, its unit said once: "15.07".
export const inMillions = (dollars: number): string =>
  (dollars / 1e6).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

// The contract's dates have no time: read and written in UTC, the same day
// in every timezone.
const day = (o: Intl.DateTimeFormatOptions) => {
  const f = new Intl.DateTimeFormat("en-US", { ...o, timeZone: "UTC" });
  return (iso: string) => f.format(new Date(`${iso}T00:00:00Z`));
};
export const dayText = day({ year: "numeric", month: "long", day: "numeric" });
export const monthText = day({ year: "numeric", month: "long" });
// A draw's day: "Saturday, January 2".
export const dateText = day({ weekday: "long", month: "long", day: "numeric" });

// A moment's day in the visitor's own timezone: "Jan 2".
const SHORT_DAY = new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric" });
export const shortDayText = (iso: string): string => SHORT_DAY.format(new Date(iso));
