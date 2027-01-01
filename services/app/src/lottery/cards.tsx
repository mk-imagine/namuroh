import type { ComponentChildren } from "preact";
import type { CurrentGame } from "../contract/lottery";
import { agoText, whenText } from "../when";
import { Bar, Key } from "./bar";
import { type Choices, GAMES, lotteryHref } from "./choices";
import { choicesOf, closed, partsOf, readAt } from "./current";
import { dateText, dollars, inDollars, money, shortDayText } from "./format";
import type { Now } from "./use-current";
import { failureWords } from "./words";

// What a ticket gives back at the games' current jackpots, a card each (ADR
// 0026, section 12), above the calculator. The pre-rendered file holds
// placeholders of the cards' size, so nothing moves when they arrive; with no
// game to show, the section goes away. `onTry`: a card's link was followed.
export function Cards({ now, onTry }: { now: Now; onTry: (choices: Choices) => void }) {
  const { state, nowMs } = now;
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
            <button id="now-retry" type="button" onClick={now.retry}>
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
