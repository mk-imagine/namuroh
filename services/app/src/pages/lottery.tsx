import { useEffect, useRef, useState } from "preact/hooks";
import { useLocation } from "preact-iso";
import type { CurrentGame } from "../contract/lottery";
import { Answer } from "../lottery/answer";
import { Assume } from "../lottery/assume";
import { Cards } from "../lottery/cards";
import {
  changed,
  type Choices,
  type Chosen,
  DEFAULTS,
  type Field,
  gameOf,
  lotteryHref,
  type Name,
  type Paths,
  type Problems,
  readChoices,
  requests,
  settle,
  showTyped,
  type Start,
  type Texts,
  textsOf,
} from "../lottery/choices";
import { gameIn, isAt, nowWords, startAt, startOf, startWords, whichWord } from "../lottery/current";
import { Curve } from "../lottery/curve";
import exampleAnswers from "../lottery/example.json";
import { ChoicesForm } from "../lottery/form";
import { money } from "../lottery/format";
import { type Answers, load } from "../lottery/load";
import { Payout, Tiers } from "../lottery/tables";
import { useCurrent } from "../lottery/use-current";
import { type Failure, failureWords, HELPLINE, NOTICE, settledWords, stillWords, unknownWords } from "../lottery/words";
import { useTitle } from "../title";
import "../lottery/lottery.css";

// The lottery calculator's screen (ADR 0026), from GET /api/lottery/... (ADR
// 0025), public: a card for each game with what a ticket gives back, on
// average, at its current jackpot, then the calculator, which starts there
// too, for a jackpot the visitor chooses. The pre-rendered file holds the
// notice, placeholders for the cards and the calculator, and, for scripts off,
// a worked example: the whole answer for the default choices. With scripts on
// it shows only where it's the answer, or the calculator is down. The
// address's choices apply in an effect, so the first render matches the file.
export const title = "Lottery calculator";
export const description =
  "What a dollar spent on Powerball or Mega Millions gives back on average, after tax, and why a bigger jackpot helps less than it seems. For entertainment, educational and demonstration purposes only.";

const TYPING_MS = 400;
const SLOW_MS = 5_000;

// The service's own answers for the defaults. The browser test fails when
// they differ from the live ones, and the unit tests check them against the
// contract, so they're cast.
const EXAMPLE = exampleAnswers as unknown as Answers;

// The last good numbers, and what they answer.
interface Shown {
  answers: Answers;
  paths: Paths;
  withIncome: boolean;
  year: number; // by the server's clock
}

export function Lottery() {
  useTitle(title);
  const { query, route } = useLocation();
  // False in the file and the first render, which match; then the address's
  // choices apply.
  const [ready, setReady] = useState(false);
  // Whether the calculator has been used: since the cards last asked, when
  // what comes doesn't push it; and at all, when it keeps its jackpot.
  const touched = useRef(false);
  const used = useRef(false);
  const touch = (e: Event) => {
    if ((e.target as Element).closest(".lottery-main, .lottery-more")) touched.current = used.current = true;
  };
  const keep = useRef<(next: CurrentGame[]) => void>(() => {});
  const now = useCurrent(touched, keep);
  const games = now.state.kind === "ok" ? now.state.games : [];
  // An address with no jackpot follows the game's current one. Until that's
  // known there's no number, and the fields are disabled.
  const { choices, unknown, follows } = readChoices(ready ? query : {}, (id) => startAt(now.start === "answered" ? games : [], id));
  const known = ready && !(follows && now.start === "waiting");
  const href = lotteryHref(choices, follows);
  const full = lotteryHref(choices); // with the jackpot, whatever the address has
  // The chosen game's current jackpot, and whether the choices are at it.
  const current = gameIn(games, choices.game);
  const atCurrent = known && current !== null && isAt(current, choices);
  // The other income is here alone: never in the address or in storage.
  const [income, setIncome] = useState(0);
  const [texts, setTexts] = useState<Texts>({ jackpot: "", tickets: "", cash: "", income: "" });
  const [problems, setProblems] = useState<Problems>({});
  // Values the address held that aren't choices, once it's rewritten.
  const [dropped, setDropped] = useState<Name[]>([]);

  const [shown, setShown] = useState<Shown | null>(null);
  const [attempt, setAttempt] = useState(0);
  const wanted = known ? requests(choices, income) : null;
  const key = wanted && [attempt, ...Object.values(wanted)].join(" ");
  // What came of the latest request, and which was slow, by `key`: an older
  // one's says nothing about the choices on the screen.
  const [settled, setSettled] = useState<{ key: string; failure: Failure | null } | null>(null);
  const [slow, setSlow] = useState<string | null>(null);
  const waiting = ready && (key === null || settled?.key !== key);
  const failure = settled !== null && settled.key === key ? settled.failure : null;

  useEffect(() => setReady(true), []);

  // The address's own move (a link, or the first visit), or another current
  // jackpot, writes the fields; a move made here came from them.
  const mine = useRef<string | null>(null);
  useEffect(() => {
    if (!known || mine.current === full) return;
    if (mine.current !== null) {
      setDropped([]);
      used.current = false;
    }
    mine.current = full;
    setTexts((t) => ({ ...t, ...textsOf(choices) }));
    setProblems({});
  }, [known, full]);

  // A refresh's jackpot doesn't change a calculator that's been used: the
  // address takes the one it has, and no longer follows.
  keep.current = (next) => {
    if (known && follows && used.current && lotteryHref({ ...choices, ...startAt(next, choices.game) }) !== full) route(full, true);
  };

  // Another's link may hold an income: it's ignored, and taken out.
  useEffect(() => {
    if (!ready || !("income" in query)) return;
    setDropped(unknown);
    route(href, true);
  }, [ready, query]);

  // One round of requests, for what the change touches. The next one, or
  // leaving the page, aborts it.
  useEffect(() => {
    if (key === null || wanted === null) return;
    const parts = changed(shown?.paths ?? null, wanted);
    if (!parts.length) return setSettled({ key, failure: null });
    const round = new AbortController();
    const slowly = setTimeout(() => setSlow(key), SLOW_MS);
    void load(wanted, parts, income, round.signal).then((r) => {
      clearTimeout(slowly);
      if (round.signal.aborted) return;
      if (r.ok) {
        const date = r.date === null ? NaN : Date.parse(r.date);
        setShown({
          answers: { ...(shown?.answers ?? EXAMPLE), ...r.answers },
          paths: wanted,
          withIncome: income > 0,
          year: new Date(Number.isNaN(date) ? Date.now() : date).getUTCFullYear(),
        });
      }
      setSettled({ key, failure: r.ok ? null : r.failure });
    });
    return () => {
      clearTimeout(slowly);
      round.abort();
    };
  }, [key]);

  // What's typed is taken in after a pause, or at once on Enter or on leaving
  // the field; a button or a select, at once with it.
  const typing = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  useEffect(() => () => clearTimeout(typing.current), []);
  const take = (t: Texts, picked: Chosen = {}) => {
    clearTimeout(typing.current);
    const next = settle(t, choices, income);
    const to = lotteryHref({ ...next.choices, ...picked });
    setTexts(next.texts);
    setProblems(next.problems);
    setIncome(next.income);
    setDropped([]);
    mine.current = to;
    // Nothing changed: the address still follows, if it did.
    const address = to === full && next.income === income ? href : to;
    if (address !== href || unknown.length) route(address, true);
  };
  const latest = useRef(take);
  latest.current = take;
  const type = (field: Field, text: string) => {
    const t = { ...texts, [field]: text };
    setTexts(t);
    clearTimeout(typing.current);
    typing.current = setTimeout(() => latest.current(t), TYPING_MS);
  };
  const leave = (field: Field, text: string) => take({ ...texts, [field]: text });
  // A jackpot's button writes the field, so it's taken in as if typed.
  const jackpot = (dollars: number) => take({ ...texts, jackpot: showTyped("jackpot", dollars) });
  // A current jackpot comes with its cash value.
  const begin = (at: Start, picked: Chosen = {}) =>
    take({ ...texts, jackpot: showTyped("jackpot", at.jackpot), cash: showTyped("cash", at.cash) }, { ...picked, ...at });
  // An option is its game's own, so it doesn't outlive a change of game. Nor
  // does a current jackpot, which gives way to the other game's.
  const game = (id: string) => {
    const picked: Chosen = { game: id, ...(gameOf(id).option !== choices.option && { option: null }) };
    if (follows || atCurrent) begin(startAt(games, id), picked);
    else take(texts, picked);
  };
  const choose = (picked: Chosen) => (picked.game === undefined ? take(texts, picked) : game(picked.game));

  // A card's link gives the calculator the card's jackpot and cash value, by
  // its address, and everything else at its default, the other income too,
  // which no address holds: so it answers as the card does. It's below the
  // cards, out of sight on a phone, so the visitor and the focus go there.
  const top = useRef<HTMLDivElement>(null);
  const tryCard = (to: Choices) => {
    clearTimeout(typing.current);
    setTexts({ ...textsOf(to), income: "" });
    setProblems({});
    setIncome(0);
    setDropped([]);
    top.current?.querySelector("h2")?.focus({ preventScroll: true });
    top.current?.scrollIntoView();
  };
  // The numbers on the page: the last good ones; before any, the example,
  // unless the address asks for something else that hasn't failed yet. So no
  // number stands under another's jackpot, and none gives way to another.
  const isExample = shown === null;
  const isDefault = full === lotteryHref(DEFAULTS) && income === 0;
  const answers = shown?.answers ?? (known && (failure !== null || isDefault) ? EXAMPLE : null);
  const busy = waiting && !isExample;
  const rules = [answers?.rules, EXAMPLE.rules].find((r) => r?.game === choices.game) ?? null;
  const said = unknown.length ? unknown : dropped;
  // Of the numbers shown, which may be another game's until the next come.
  const which = answers ? whichWord(gameIn(games, answers.value.game), answers.value, now.nowMs) : "a";
  // The button's place is kept until the answer, and after one that came while
  // the calculator was being used.
  const noNow = now.state.kind === "loading" || now.state.held ? "blank" : null;
  return (
    <div
      id="lottery"
      data-numbers={answers === null ? "none" : isExample ? "example" : "live"}
      onFocusIn={touch}
      onPointerDown={touch}
      onInput={touch}
    >
      <div class="lottery-head">
        <div class="lottery-lede">
          <h1 id="lottery-title">Why a lottery ticket loses money</h1>
          <p class="lede">
            On average, a ticket gives back less than it costs. A bigger jackpot helps less than it seems to: more people play, so more winners
            split it.
          </p>
        </div>
        <Notice />
      </div>
      <Cards now={now} onTry={tryCard} />
      <div class="lottery-try" ref={top}>
        <h2 tabIndex={-1}>Try any jackpot</h2>
        <p id="lottery-start">
          What a dollar would give back at a jackpot you choose.{" "}
          {now.start !== "waiting" && startWords(current, choices, now.nowMs, follows, now.start === "missed")}
        </p>
      </div>
      <p class="no-script" id="lottery-noscript">
        The numbers below are a worked example, for a {money(DEFAULTS.jackpot)} jackpot. Changing them needs JavaScript, which is off.
      </p>
      <p class="lottery-status">
        <span role="status" id="lottery-status">
          {!waiting && failure === null && shown && <span class="visually-hidden">{settledWords(shown.answers.value)}</span>}
          {waiting && key !== null && slow === key && <span>The calculator is slow to answer…</span>}
          {said.length > 0 && <span>{unknownWords(said)}</span>}
        </span>
      </p>
      {failure !== null && answers && (
        <div role="alert" id="lottery-error">
          <p>
            {failureWords(failure)} {stillWords(answers.value, isExample, choices)}
          </p>
          {failure === 400 ? (
            <p>
              Try <a href="/lottery">the default choices</a>.
            </p>
          ) : (
            <button id="lottery-retry" type="button" onClick={() => setAttempt((a) => a + 1)}>
              Try again
            </button>
          )}
        </div>
      )}
      <div class="lottery-main needs-script">
        {answers ? <Answer value={answers.value} curve={answers.curve} which={which} busy={busy} /> : <Waiting title="Working it out…" answer />}
        <ChoicesForm
          ready={known}
          choices={choices}
          texts={texts}
          problems={problems}
          rules={rules}
          value={busy ? null : (answers?.value ?? null)}
          now={current ? { words: nowWords(current, now.nowMs), chosen: atCurrent } : noNow}
          onType={type}
          onLeave={leave}
          onJackpot={jackpot}
          onNow={() => current && begin(startOf(current))}
          onChoose={choose}
        />
        {answers ? <Curve value={answers.value} curve={answers.curve} alone={answers.alone} busy={busy} /> : <Waiting title="Bigger jackpots, more sharing" curve />}
      </div>
      <div class="lottery-more needs-script">
        {answers ? <Tiers rules={answers.rules} value={answers.value} busy={busy} /> : <Waiting title="What a play can win" />}
        {answers ? <Payout payout={answers.payout} busy={busy} /> : <Waiting title="If you won it alone: cash, or yearly payments" />}
      </div>
      {answers && <Assume answers={answers} withIncome={shown?.withIncome ?? false} year={shown?.year ?? null} busy={busy} />}
      {!ready && <Example />}
    </div>
  );
}

// The worked example, in the file alone, for scripts off: with them on, it
// would turn into another number once the current jackpots came.
function Example() {
  const { rules, value, curve, alone, payout } = EXAMPLE;
  return (
    <div class="no-script lottery-example">
      <div class="lottery-main">
        <Answer value={value} curve={curve} which="a" busy={false} />
        <Curve value={value} curve={curve} alone={alone} busy={false} />
      </div>
      <div class="lottery-more">
        <Tiers rules={rules} value={value} busy={false} />
        <Payout payout={payout} busy={false} />
      </div>
      <Assume answers={EXAMPLE} withIncome={false} year={null} busy={false} />
    </div>
  );
}

// ADR 0025, section 7's notice, above the numbers, with the helpline as its
// last paragraph: in the file, with scripts off, and in an embed. What else a
// visitor should know stands where it applies: the prize table's caption, the
// option's hint, and what the numbers assume.
function Notice() {
  return (
    <div class="notice-disclaimer" id="lottery-notice">
      <p>
        <span class="notice-label">Notice</span> {NOTICE}
      </p>
      <p id="lottery-helpline">
        {HELPLINE.before}
        <a class="whole" href={HELPLINE.href}>{HELPLINE.number}</a>
        {HELPLINE.after}
      </p>
    </div>
  );
}

// In a section's place until its numbers come. The answer's keeps most of its
// height, so the choices under it hardly move.
function Waiting({ title, answer = false, curve = false }: { title: string; answer?: boolean; curve?: boolean }) {
  return (
    <section class={`is-waiting${answer ? " for-answer" : ""}${curve ? " lottery-curve" : ""}`} aria-busy="true">
      <h2>{title}</h2>
      <div class={curve ? "bar tall" : "bar"} aria-hidden="true" />
      <div class="bar" aria-hidden="true" />
      <div class="bar" aria-hidden="true" />
    </section>
  );
}
