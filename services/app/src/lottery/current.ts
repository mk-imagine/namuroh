// What a card says of a game's current jackpot (ADR 0026, section 12), from
// GET /api/lottery/current. Node's tests run it as it is.
import type { Current, CurrentGame } from "../contract/lottery";
import { type Choices, DEFAULTS, GAMES } from "./choices.ts";

// The contract: a jackpot is old when it was read more than 36 hours ago.
const OLD_MS = 36 * 3_600_000;

// In the order the calculator offers the games.
const place = (g: CurrentGame) => {
  const i = GAMES.findIndex((known) => known.id === g.game);
  return i < 0 ? GAMES.length : i;
};
export const inOrder = (c: Current): CurrentGame[] => [...c.games].sort((a, b) => place(a) - place(b));

// The calculator's choices that give the card's own answer: its cash value
// too, or the calculator would work out another.
export const choicesOf = (g: CurrentGame): Choices => ({ ...DEFAULTS, game: g.game, jackpot: g.jackpot, cash: g.cash });

// Past it, the next draw's jackpot isn't in yet.
export const closed = (g: CurrentGame, nowMs: number): boolean => nowMs >= Date.parse(g.closes_at);

// The parts as shown, in cents, so they add up to the total shown.
export function partsOf(g: CurrentGame): { total: number; small: number; jackpot: number } {
  const [total, small] = [g.total, g.small].map((r) => Math.round(r.after_tax * 100)) as [number, number];
  return { total, small, jackpot: total - small };
}

// When the jackpots were read: the one read first, if they differ.
export const readAt = (games: readonly CurrentGame[]): string | null =>
  games.reduce<string | null>((first, g) => (first === null || Date.parse(g.as_of) < Date.parse(first) ? g.as_of : first), null);

const LIST = new Intl.ListFormat("en-US", { style: "long", type: "conjunction" });

// How old the jackpots are, past 36 hours; null while none is.
export function oldWords(games: readonly CurrentGame[], nowMs: number): string | null {
  const old = games.filter((g) => nowMs - Date.parse(g.as_of) > OLD_MS);
  const first = readAt(old);
  if (first === null) return null;
  const hours = Math.floor((nowMs - Date.parse(first)) / 3_600_000);
  const age = hours < 72 ? `${hours} hours` : `${Math.floor(hours / 24)} days`;
  const many = old.length > 1;
  const which = old.length === games.length && many ? "These jackpots" : `The ${LIST.format(old.map((g) => g.name))} jackpot${many ? "s" : ""}`;
  return `${which} ${many ? "were" : "was"} read ${age} ago, and may have changed since.`;
}
