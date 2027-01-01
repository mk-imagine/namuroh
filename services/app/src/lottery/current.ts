// What the page says of a game's current jackpot, on its card and in the
// calculator, which starts there (ADR 0026, sections 2 and 12), from GET
// /api/lottery/current. Node's tests run it as it is.
import type { Current, CurrentGame, Value } from "../contract/lottery";
import { type Choices, DEFAULTS, GAMES, type Start } from "./choices.ts";
import { money } from "./format.ts";

// The contract: a jackpot is old when it was read more than 36 hours ago.
const OLD_MS = 36 * 3_600_000;

// In the order the calculator offers the games.
const place = (g: CurrentGame) => {
  const i = GAMES.findIndex((known) => known.id === g.game);
  return i < 0 ? GAMES.length : i;
};
export const inOrder = (c: Current): CurrentGame[] => [...c.games].sort((a, b) => place(a) - place(b));

// Its cash value too, or the calculator would work out another.
export const startOf = (g: Start): Start => ({ jackpot: g.jackpot, cash: g.cash });
export const gameIn = (games: readonly CurrentGame[], id: string): CurrentGame | null => games.find((g) => g.game === id) ?? null;
// Where the calculator starts for a game: at its current jackpot, or, with
// none, at the default.
export const startAt = (games: readonly CurrentGame[], id: string): Start => startOf(gameIn(games, id) ?? DEFAULTS);
// The calculator's choices that give the card's own answer.
export const choicesOf = (g: CurrentGame): Choices => ({ ...DEFAULTS, game: g.game, ...startOf(g) });
// Whether these choices, or an answer, are at the game's current jackpot.
export const isAt = (g: CurrentGame, c: { game: string; jackpot: number; cash: number | null }): boolean =>
  c.game === g.game && c.jackpot === g.jackpot && c.cash === g.cash;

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

const isOld = (g: CurrentGame, nowMs: number) => nowMs - Date.parse(g.as_of) > OLD_MS;
// "50 hours", "4 days".
function age(as_of: string, nowMs: number): string {
  const hours = Math.floor((nowMs - Date.parse(as_of)) / 3_600_000);
  return hours < 72 ? `${hours} hours` : `${Math.floor(hours / 24)} days`;
}

// How old the jackpots are, past 36 hours; null while none is.
export function oldWords(games: readonly CurrentGame[], nowMs: number): string | null {
  const old = games.filter((g) => isOld(g, nowMs));
  const first = readAt(old);
  if (first === null) return null;
  const many = old.length > 1;
  const which = old.length === games.length && many ? "These jackpots" : `The ${LIST.format(old.map((g) => g.name))} jackpot${many ? "s" : ""}`;
  return `${which} ${many ? "were" : "was"} read ${age(first, nowMs)} ago, and may have changed since.`;
}

// --- In the calculator --------------------------------------------------------

// Whether the jackpot may be called today's: not once its sales have closed,
// since the next draw's isn't in yet, and not once it's old.
const isTodays = (g: CurrentGame, nowMs: number): boolean => !closed(g, nowMs) && !isOld(g, nowMs);

// The jackpot's button.
export const nowWords = (g: CurrentGame, nowMs: number): string => `${isTodays(g, nowMs) ? "Today's" : "Latest"} jackpot: ${money(g.jackpot)}`;

// Which jackpot an answer is for, in its heading.
export function whichWord(g: CurrentGame | null, v: Value, nowMs: number): "a" | "today's" | "the latest" {
  return !g || !isAt(g, v) ? "a" : isTodays(g, nowMs) ? "today's" : "the latest";
}

// Where the calculator starts, after a sentence that ends in "a jackpot you
// choose", while it's there; null once it's elsewhere.
// `missed`: no answer came by the limit, whatever has come since.
export function startWords(g: CurrentGame | null, c: Choices, nowMs: number, follows: boolean, missed: boolean): string | null {
  if (g && isAt(g, c)) {
    if (isOld(g, nowMs)) return `It starts at the latest jackpot we have, read ${age(g.as_of, nowMs)} ago.`;
    if (closed(g, nowMs)) return "It starts at the latest jackpot: the next isn't in yet.";
    return "It starts at today's jackpot.";
  }
  if ((g && !follows) || c.jackpot !== DEFAULTS.jackpot || c.cash !== null) return null;
  const instead = `so it starts at ${money(DEFAULTS.jackpot)}.`;
  return missed ? `Today's didn't come in time, ${instead}` : `There's no current one, ${instead}`;
}
