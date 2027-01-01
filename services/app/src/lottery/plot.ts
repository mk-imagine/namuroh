// The curve (ADR 0026, section 3): where its lines go, what they say in a
// sentence, and the point at a jackpot. The plot's units are millions of
// dollars across and tenths of a cent up, whole numbers both, stretched to
// the plot's width. Node's tests run it as it is.
import type { Curve, CurvePoint, Value } from "../contract/lottery";
import { CURVE } from "./choices.ts";
import { cents, money } from "./format.ts";

export type Point = Pick<CurvePoint, "jackpot" | "tickets" | "shared_chance" | "per_dollar_after_tax">;

export const WIDTH = CURVE.max / 1e6;
export const X_TICKS = [0, 500, 1000, 1500, 2000] as const; // in millions

export const x = (jackpot: number): number => Math.round(jackpot / 1e6);

// The plot's top, and its even steps down to 0: $1.25 in quarters, so the $1
// line is always there, or higher in halves when a choice takes a line above.
export interface Scale {
  top: number;
  step: number;
}
export function scale(returns: readonly number[]): Scale {
  const most = Math.max(...returns);
  return most <= 1.25 ? { top: 1.25, step: 0.25 } : { top: Math.ceil(most * 2) / 2, step: 0.5 };
}
export const height = (s: Scale): number => s.top * 1000;
export const y = (s: Scale, dollars: number): number => Math.round((s.top - dollars) * 1000);
// Each step's line but 0, from the top.
export const steps = (s: Scale): number[] => Array.from({ length: Math.round(s.top / s.step) }, (_, i) => s.top - i * s.step);

const line = (s: Scale, points: readonly Point[]): string => points.map((p) => `${x(p.jackpot)} ${y(s, p.per_dollar_after_tax)}`).join("L");

export interface Lines {
  known: string; // with others playing, to the largest jackpot the estimate was fitted to
  beyond: string; // and past it; "" when nothing is
  alone: string; // if no one else played
  gap: string; // between the two: what sharing takes
}
export function lines(s: Scale, curve: Curve, alone: Curve): Lines {
  const last = curve.fitted_jackpot_max ?? Infinity;
  const within = curve.points.filter((p) => p.jackpot <= last).length;
  const known = curve.points.slice(0, within);
  // From the last known point, so the two parts meet.
  const beyond = curve.points.slice(Math.max(0, within - 1));
  return {
    known: known.length > 1 ? `M${line(s, known)}` : "",
    beyond: beyond.length > 1 ? `M${line(s, beyond)}` : "",
    alone: `M${line(s, alone.points)}`,
    gap: `M${line(s, curve.points)}L${line(s, [...alone.points].reverse())}Z`,
  };
}

// The index of the point nearest a place across the plot, from 0 to 1.
export function nearest(curve: Curve, across: number): number {
  const jackpot = across * CURVE.max;
  const off = (p: Point) => Math.abs(p.jackpot - jackpot);
  return curve.points.reduce((best, p, i) => (off(p) < off(curve.points[best]!) ? i : best), 0);
}

// The curve at any jackpot in its range: a point's own numbers, or in
// between two, a straight line's. None outside it.
export function at(curve: Curve, jackpot: number): Point | null {
  const i = curve.points.findIndex((p) => p.jackpot >= jackpot);
  const b = curve.points[i];
  if (!b) return null;
  if (b.jackpot === jackpot) return b;
  const a = curve.points[i - 1];
  if (!a) return null;
  const share = (jackpot - a.jackpot) / (b.jackpot - a.jackpot);
  const mid = (from: number, to: number) => from + (to - from) * share;
  return {
    jackpot,
    tickets: Math.round(mid(a.tickets, b.tickets)),
    shared_chance: mid(a.shared_chance, b.shared_chance),
    per_dollar_after_tax: mid(a.per_dollar_after_tax, b.per_dollar_after_tax),
  };
}

// The highest point, and whether the line falls after it.
export function peak(curve: Curve): { point: Point; falls: boolean } {
  const points: readonly Point[] = curve.points;
  const point = points.reduce((a, b) => (b.per_dollar_after_tax > a.per_dollar_after_tax ? b : a));
  return { point, falls: point !== points.at(-1) };
}

const jackpotOf = money(CURVE.max);

// The curve in a sentence or two: its text alternative.
export function curveLabel(curve: Curve, alone: Curve): string {
  const first: Point = curve.points[0]!;
  const { point, falls } = peak(curve);
  const even = curve.break_even_after_tax;
  const alonesEven = alone.break_even_after_tax;
  return (
    `Line chart: what each $1 spent on ${curve.name} gives back on average, after federal tax, by jackpot. ` +
    `With other people playing, it rises from ${cents(first.per_dollar_after_tax)} at ${money(first.jackpot)} ` +
    `to ${cents(point.per_dollar_after_tax)} ${falls ? `near ${money(point.jackpot)}, then falls` : `at ${money(point.jackpot)}`}` +
    `${even === undefined ? "" : `, and passes $1 at ${money(even)}`}. ` +
    `If no one else played, it ${alonesEven === undefined ? "wouldn't reach $1" : `would pass $1 at ${money(alonesEven)}`}. ` +
    "The table below has the numbers."
  );
}

// Under the curve: what it shows, its peak, and what it would take to pay
// back.
export function caption(curve: Curve, alone: Curve): string[] {
  const { point, falls } = peak(curve);
  const even = curve.break_even_after_tax;
  const alonesEven = alone.break_even_after_tax;
  const before = curve.break_even_before_tax;
  const most = `${falls ? "it peaks at" : "the most is"} ${cents(point.per_dollar_after_tax)}, ${falls ? "near" : "at"} ${money(point.jackpot)}`;
  const past = curve.fitted_jackpot_max !== undefined && curve.fitted_jackpot_max < CURVE.max;
  return [
    "What every $1 spent gives back, on average, after federal tax. The shaded gap is what sharing takes.",
    even === undefined
      ? `With other people playing, ${most}: no jackpot up to ${jackpotOf}, the largest so far, pays back what a play costs.`
      : `With other people playing, ${most}. With these choices a play pays back what it costs from ${money(even)}.`,
    ...(alonesEven === undefined
      ? even === undefined ? ["None would even if no one else played."] : []
      : [`If no one else played, that would take ${money(alonesEven)}.`]),
    ...(past ? [`Dashed: past ${money(curve.fitted_jackpot_max!)}, larger than any draw behind the estimate.`] : []),
    before === undefined ? "Before tax, none in this range pays back either." : `Before tax, it would pay back from ${money(before)}.`,
  ];
}

// The two values at the chosen jackpot, or at the point under the pointer.
export function readout(value: Value, curve: Curve, alone: Curve, pointed: number | null): { at: string; says: string } {
  const say = (others: number, how: string, none: number) => `${cents(others)} back with ${how}, ${cents(none)} if no one else played.`;
  const [p, q] = pointed === null ? [] : [curve.points[pointed], alone.points[pointed]];
  if (p && q) return { at: money(p.jackpot), says: say(p.per_dollar_after_tax, "other people playing", q.per_dollar_after_tax) };
  const here = at(alone, value.jackpot);
  if (!here) {
    return {
      at: money(value.jackpot),
      says:
        value.jackpot > CURVE.max
          ? `not on the curve, since no jackpot has been that large. The largest so far was ${jackpotOf}.`
          : `not on the curve, which starts at ${money(CURVE.min)}.`,
    };
  }
  const how =
    value.tickets_from === "given" ? "the other tickets you gave" : value.cash_from === "given" ? `a cash value of ${money(value.cash)}` : "other people playing";
  return { at: money(value.jackpot), says: say(value.total.per_dollar_after_tax, how, here.per_dollar_after_tax) };
}
