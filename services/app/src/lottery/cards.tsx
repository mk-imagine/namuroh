import type { ComponentChildren } from "preact";
import { useEffect, useRef, useState } from "preact/hooks";
import type { Current, CurrentGame } from "../contract/lottery";
import { agoText, whenText } from "../when";
import { Bar, Key } from "./bar";
import { type Choices, GAMES, lotteryHref } from "./choices";
import { choicesOf, closed, inOrder, oldWords, partsOf, readAt } from "./current";
import { dateText, dollars, inDollars, money, shortDayText } from "./format";
import { loadCurrent } from "./load";
import { type Failure, failureWords } from "./words";

const REFRESH_MS = 15 * 60_000;

// `held`: the calculator below was being used when this came, so the section
// keeps the placeholders' height whatever it shows.
type State =
  | { kind: "loading" }
  | { kind: "failed"; failure: Failure; held: boolean }
  | { kind: "ok"; source: string; games: CurrentGame[]; old: string | null; held: boolean };

// What a ticket gives back at the games' current jackpots, a card each (ADR
// 0026, section 12), above the calculator. Its state is its own: whatever
// comes of this request, the calculator doesn't change. The pre-rendered file
// holds placeholders of the cards' size, so nothing moves when they arrive;
// with no game to show, the section goes away. `touched`: set by the page
// when the calculator is used. `onTry`: a card's link was followed.
export function Cards({ touched, onTry }: { touched: { current: boolean }; onTry: (choices: Choices) => void }) {
  const [state, setState] = useState<State>({ kind: "loading" });
  // The server's clock less the browser's, from the answer's Date: an old
  // jackpot and a closed draw go by the server's time, as quake watch's do.
  const offset = useRef(0);
  const serverNow = () => Date.now() + offset.current;
  const [nowMs, setNowMs] = useState(0);
  const round = useRef<AbortController | null>(null);
  const askedAt = useRef(0);

  // `quietly`: a refresh, which keeps what's shown unless a new answer comes
  // while the calculator isn't being used.
  const ask = (quietly: boolean) => {
    round.current?.abort();
    const mine = new AbortController();
    round.current = mine;
    askedAt.current = Date.now();
    touched.current = false;
    if (!quietly) setState({ kind: "loading" });
    void loadCurrent(mine.signal).then((r) => {
      const held = touched.current;
      if (mine.signal.aborted || (quietly && (held || !r.ok))) return;
      if (!r.ok) return setState({ kind: "failed", failure: r.failure, held });
      const date = r.date === null ? NaN : Date.parse(r.date);
      if (!Number.isNaN(date)) offset.current = date - Date.now();
      const games = inOrder(r.body);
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
    ask(false);
    const tick = setInterval(() => setNowMs(serverNow()), 60_000);
    const back = () => {
      if (document.visibilityState === "visible" && Date.now() - askedAt.current >= REFRESH_MS) ask(true);
    };
    document.addEventListener("visibilitychange", back);
    return () => {
      round.current?.abort();
      clearInterval(tick);
      document.removeEventListener("visibilitychange", back);
    };
  }, []);

  const loading = state.kind === "loading";
  const games = state.kind === "ok" ? state.games : [];
  const held = !loading && state.held;
  const failed = state.kind === "failed";
  const empty = state.kind === "ok" && games.length === 0;
  if (empty && !held) return null;
  const blanks = loading || held ? Math.max(0, GAMES.length - games.length) : 0;
  const asOf = readAt(games);
  return (
    <section
      class={`lottery-now${loading ? " is-waiting" : ""}${empty ? " is-blank" : ""}`}
      id="lottery-now"
      aria-labelledby="now-title"
      aria-busy={loading ? "true" : undefined}
    >
      <h2 id="now-title">What a ticket gives back right now</h2>
      <p class="no-script" id="now-noscript">Today's numbers need JavaScript, which is off. The example below doesn't.</p>
      <div class="now-body needs-script">
        {loading && <p class="visually-hidden">Loading…</p>}
        {state.kind === "ok" && state.old && (
          <div class="notice-warning" id="lottery-old">
            <p>
              <span class="notice-label">Old</span> {state.old}
            </p>
          </div>
        )}
        {failed && (
          <div role="alert" id="now-error">
            <p>The current jackpots didn't load. {failureWords(state.failure)}</p>
            <button id="now-retry" type="button" onClick={() => ask(false)}>
              Try again
            </button>
          </div>
        )}
        {(!failed || held) && (
          <div class={`now-cards${failed ? " is-blank" : ""}`}>
            <ul class="cards">
              {games.map((g) => <Card key={g.game} game={g} closed={closed(g, nowMs)} onTry={onTry} />)}
              {Array.from({ length: blanks }, (_, i) => <Card key={i} game={null} blank={!loading} />)}
            </ul>
            <div class="source">
              <p class="as-of">
                {asOf !== null && state.kind === "ok" ? (
                  <>
                    The jackpots are the {state.source}'s, as of <time dateTime={asOf}>{whenText(asOf)}</time>, your time ({agoText(asOf, nowMs)}).
                  </>
                ) : (
                  <Blank />
                )}
              </p>
              <p>
                After federal tax, for one person with no other income. The smaller prizes are those paid{" "}
                {games[0]?.prizes_apply ?? "outside California"}, which pays its own from a pool.
              </p>
            </div>
          </div>
        )}
      </div>
    </section>
  );
}

type CardProps =
  | { game: CurrentGame; closed: boolean; onTry: (choices: Choices) => void }
  | { game: null; blank: boolean }; // blank: nothing shows, and its place is kept

// A game's card, or its placeholder. The one component draws both, so they
// have the same height, and every state fits in it: once sales have closed,
// the card says so in the lines it has.
function Card(p: CardProps) {
  const g = p.game;
  const or = (text: ComponentChildren) => (g ? text : <Blank />);
  const shown = g && partsOf(g);
  const over = p.game !== null && p.closed;
  const choices = g && choicesOf(g);
  const follow = (e: MouseEvent) => {
    if (p.game === null || !choices || e.button || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
    p.onTry(choices);
  };
  return (
    <li class={`card${p.game === null && p.blank ? " is-blank" : ""}`} data-game={g?.game} aria-hidden={g ? undefined : "true"}>
      <div class="card-head">
        <h3>{or(g?.name)}</h3>
        {g && over && <p class="card-closed">Sales closed {shortDayText(g.closes_at)}</p>}
      </div>
      <p class="back">
        <span class="back-value">{or(shown && inDollars(shown.total))}</span>{" "}
        <span class="back-words">{or(g && `back, on average, for a ${dollars(g.price)} ticket`)}</span>
      </p>
      <Bar small={g ? Math.round(g.small.per_dollar_after_tax * 1000) : 0} jackpot={g ? Math.round(g.jackpot_part.per_dollar_after_tax * 1000) : 0} />
      <ul class="keys">
        <li><Key part="small" /> Smaller prizes: {or(shown && inDollars(shown.small))}</li>
        <li><Key part="jackpot" /> The jackpot: {or(shown && inDollars(shown.jackpot))}</li>
      </ul>
      <dl class="facts">
        <div>
          <dt>Jackpot</dt>
          <dd class="amounts">
            {g ? (
              <>
                <span class="whole">{money(g.jackpot)},</span> <span class="whole">or {money(g.cash)} in cash</span>
              </>
            ) : (
              <>
                <span><Blank /></span> <span><Blank /></span>
              </>
            )}
          </dd>
        </div>
        <div>
          <dt>Next draw</dt>
          <dd>{or(g && (over ? "Its jackpot isn't in yet" : dateText(g.draw_date)))}</dd>
        </div>
        <div>
          <dt>Before tax</dt>
          <dd>{or(g && `${inDollars(Math.round(g.total.before_tax * 100))} back`)}</dd>
        </div>
      </dl>
      {g && choices ? (
        <a class="to-calculator" href={lotteryHref(choices)} onClick={follow}>
          Try it in the calculator<span class="visually-hidden"> with the {g.name} jackpot</span>
        </a>
      ) : (
        <span class="to-calculator"><Blank /></span>
      )}
    </li>
  );
}

// A gray bar on a line of the text's own height.
const Blank = () => <span class="blank">{"\u00a0"}</span>;
