import { useEffect, useRef, useState } from "preact/hooks";
import type { CurrentGame } from "../contract/lottery";
import { inOrder, oldWords } from "./current";
import { loadCurrent } from "./load";
import type { Failure } from "./words";

const REFRESH_MS = 15 * 60_000;
// How long the calculator waits for the jackpot it starts at, with no number
// on it. The answer takes a few tenths of a second; the calculator's own line
// on a slow answer comes after 5 s, and its five requests come after this.
const START_MS = 3_000;

// `held`: the calculator was being used when this came, so the cards' section
// keeps the placeholders' height whatever it shows.
type State =
  | { kind: "loading" }
  | { kind: "failed"; failure: Failure; held: boolean }
  | { kind: "ok"; source: string; games: CurrentGame[]; old: string | null; held: boolean };

export interface Now {
  state: State; // the latest answer, for the cards
  // What the calculator starts at: waiting for an answer; missed, when none
  // came in time; or the answer's jackpot.
  start: "waiting" | "missed" | "answered";
  nowMs: number; // by the server's clock, to the minute
  retry: () => void;
}

// The games' current jackpots (ADR 0026, section 12), asked for once, for the
// cards and for the calculator's start. `touched`: set by the page when the
// calculator is used. `before`: called with the jackpots the calculator is
// about to follow, so the page can keep the one in use.
export function useCurrent(touched: { current: boolean }, before: { current: (games: CurrentGame[]) => void }): Now {
  const [state, setState] = useState<State>({ kind: "loading" });
  const [start, setStart] = useState<Now["start"]>("waiting");
  // The server's clock less the browser's, from the answer's Date: an old
  // jackpot and a closed draw go by the server's time, as quake watch's do.
  const offset = useRef(0);
  const serverNow = () => Date.now() + offset.current;
  const [nowMs, setNowMs] = useState(0);
  const round = useRef<AbortController | null>(null);
  const askedAt = useRef(0);

  // `quietly`: a refresh, which keeps what's shown unless a new answer comes
  // while the calculator isn't being used.
  const ask = (how: "opening" | "again" | "quietly") => {
    round.current?.abort();
    const mine = new AbortController();
    round.current = mine;
    askedAt.current = Date.now();
    touched.current = false;
    if (how !== "quietly") setState({ kind: "loading" });
    // Past the limit, the opening's answer is for the cards alone: the
    // calculator has numbers by then, and they don't change by themselves.
    let late = false;
    const missed = () => {
      late = true;
      setStart("missed");
    };
    const limit = how === "opening" ? setTimeout(missed, START_MS) : undefined;
    void loadCurrent(mine.signal).then((r) => {
      clearTimeout(limit);
      const held = touched.current;
      if (mine.signal.aborted || (how === "quietly" && (held || !r.ok))) return;
      const games = r.ok ? inOrder(r.body) : [];
      if (!late) {
        before.current(games);
        setStart(r.ok ? "answered" : "missed");
      }
      if (!r.ok) return setState({ kind: "failed", failure: r.failure, held });
      const date = r.date === null ? NaN : Date.parse(r.date);
      if (!Number.isNaN(date)) offset.current = date - Date.now();
      setNowMs(serverNow());
      // Held, the warning would push the calculator: the line under the cards
      // still says when the jackpots were read.
      setState({ kind: "ok", source: r.body.source, games, old: held ? null : oldWords(games, serverNow()), held });
    });
  };

  // Every minute, whether a draw's sales have closed, and how long ago the
  // jackpots were read. They're asked for again when the tab comes back after
  // 15 minutes away.
  useEffect(() => {
    ask("opening");
    const tick = setInterval(() => setNowMs(serverNow()), 60_000);
    const back = () => {
      if (document.visibilityState === "visible" && Date.now() - askedAt.current >= REFRESH_MS) ask("quietly");
    };
    document.addEventListener("visibilitychange", back);
    return () => {
      round.current?.abort();
      clearInterval(tick);
      document.removeEventListener("visibilitychange", back);
    };
  }, []);

  return { state, start, nowMs, retry: () => ask("again") };
}
