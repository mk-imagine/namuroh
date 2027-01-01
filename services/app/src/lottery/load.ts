// The lottery calculator's answers, from GET /api/lottery/games/{game}... and
// GET /api/lottery/current (ADR 0025, public), each cast to its contract's
// type (ADR 0008, rule 3).
import { getJSON } from "../api";
import type { Current, Curve, Game, Payout, Value } from "../contract/lottery";
import type { Part, Paths } from "./choices";
import type { Failure } from "./words";

export interface Answers {
  rules: Game;
  value: Value;
  curve: Curve; // with the tickets estimated
  alone: Curve; // with no other ticket
  payout: Payout;
}

type Got<T> = { ok: true; body: T; date: string | null } | { ok: false; failure: Failure };

async function get<T>(path: string, options: Parameters<typeof getJSON>[1]): Promise<Got<T>> {
  try {
    const r = await getJSON<T>(path, options);
    if (r.kind !== "ok") return { ok: false, failure: r.kind === "signed-out" ? 401 : r.status };
    return { ok: true, body: r.body, date: r.date };
  } catch {
    return { ok: false, failure: "unreadable" }; // not JSON
  }
}

// The games' current jackpots, for the cards (ADR 0026, section 12).
export const loadCurrent = (signal: AbortSignal): Promise<Got<Current>> => get("/api/lottery/current", { signal });

export type Loaded = { ok: true; answers: Partial<Answers>; date: string | null } | { ok: false; failure: Failure };

// The parts asked for, all of them or a failure: numbers from two different
// choices are never shown together. A request that has other income in its
// address isn't kept in the browser's cache, nor is its answer.
export async function load(paths: Paths, parts: readonly Part[], income: number, signal: AbortSignal): Promise<Loaded> {
  const one = async <P extends Part>(part: P): Promise<Loaded> => {
    const cache = income > 0 && part !== "rules" ? "no-store" : "default";
    const r = await get<Answers[P]>(paths[part], { signal, cache });
    return r.ok ? { ok: true, answers: { [part]: r.body }, date: r.date } : r;
  };
  let date: string | null = null;
  const answers: Partial<Answers> = {};
  for (const r of await Promise.all(parts.map(one))) {
    if (!r.ok) return r;
    Object.assign(answers, r.answers);
    date ??= r.date;
  }
  return { ok: true, answers, date };
}
