import { useEffect, useRef, useState } from "preact/hooks";
import { useLocation } from "preact-iso";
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
  type Texts,
  textsOf,
} from "../lottery/choices";
import { Curve } from "../lottery/curve";
import exampleAnswers from "../lottery/example.json";
import { ChoicesForm } from "../lottery/form";
import { type Answers, load } from "../lottery/load";
import { Payout, Tiers } from "../lottery/tables";
import { type Failure, failureWords, HELPLINE, NOTICE, settledWords, stillWords, unknownWords } from "../lottery/words";
import { useTitle } from "../title";
import "../lottery/lottery.css";

// The lottery calculator's screen (ADR 0026), from GET /api/lottery/... (ADR
// 0025), public: a card for each game with what a ticket gives back, on
// average, at its current jackpot, then the calculator, for a jackpot the
// visitor chooses. The pre-rendered file holds the notice, placeholders for
// the cards, and a worked example, the whole calculator for the default
// choices, with the fields disabled: so the point is there with scripts off,
// and when the calculator is down. The address's choices apply in an effect,
// so the first render matches the file.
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
  // choices apply, and the fields are enabled.
  const [ready, setReady] = useState(false);
  const { choices, unknown } = ready ? readChoices(query) : { choices: DEFAULTS, unknown: [] as Name[] };
  const href = lotteryHref(choices);
  // The other income is here alone: never in the address or in storage.
  const [income, setIncome] = useState(0);
  const [texts, setTexts] = useState<Texts>({ ...textsOf(DEFAULTS), income: "" });
  const [problems, setProblems] = useState<Problems>({});
  // Values the address held that aren't choices, once it's rewritten.
  const [dropped, setDropped] = useState<Name[]>([]);

  const [shown, setShown] = useState<Shown | null>(null);
  const [attempt, setAttempt] = useState(0);
  const wanted = ready ? requests(choices, income) : null;
  const key = wanted && [attempt, ...Object.values(wanted)].join(" ");
  // What came of the latest request, and which was slow, by `key`: an older
  // one's says nothing about the choices on the screen.
  const [settled, setSettled] = useState<{ key: string; failure: Failure | null } | null>(null);
  const [slow, setSlow] = useState<string | null>(null);
  const waiting = key !== null && settled?.key !== key;
  const failure = settled !== null && settled.key === key ? settled.failure : null;

  useEffect(() => setReady(true), []);

  // The address's own move (a link, or the first visit) writes the fields;
  // a move made here came from them.
  const mine = useRef<string | null>(null);
  useEffect(() => {
    if (!ready || mine.current === href) return;
    mine.current = href;
    setTexts((t) => ({ ...t, ...textsOf(choices) }));
    setProblems({});
    setDropped([]);
  }, [ready, href]);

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
  const take = (t: Texts, chosen: Chosen = {}) => {
    clearTimeout(typing.current);
    const next = settle(t, choices, income);
    setProblems(next.problems);
    setIncome(next.income);
    setDropped([]);
    const to = lotteryHref({ ...next.choices, ...chosen });
    mine.current = to;
    if (to !== href || unknown.length) route(to, true);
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
  const jackpot = (dollars: number) => {
    const t = { ...texts, jackpot: showTyped("jackpot", dollars) };
    setTexts(t);
    take(t);
  };
  // An option is its game's own, so it doesn't outlive a change of game.
  const choose = (chosen: Chosen) =>
    take(texts, chosen.game === undefined || gameOf(chosen.game).option === choices.option ? chosen : { ...chosen, option: null });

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
  // Whether the calculator has been used since the cards last asked: what
  // comes then doesn't push it.
  const touched = useRef(false);
  const touch = (e: Event) => {
    if ((e.target as Element).closest(".lottery-main, .lottery-more")) touched.current = true;
  };

  // The numbers on the page: the last good ones; before any, the example,
  // unless the address asks for something else that hasn't failed yet. So no
  // number stands under another's jackpot.
  const isExample = shown === null;
  const answers = shown?.answers ?? (key === null || failure !== null || (href === "/lottery" && income === 0) ? EXAMPLE : null);
  const busy = waiting && !isExample;
  const rules = [answers?.rules, EXAMPLE.rules].find((r) => r?.game === choices.game) ?? null;
  const said = unknown.length ? unknown : dropped;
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
      <Cards touched={touched} onTry={tryCard} />
      <div class="lottery-try" ref={top}>
        <h2 tabIndex={-1}>Try any jackpot</h2>
        <p>What a dollar would give back at a jackpot you choose. It starts at $1 billion.</p>
      </div>
      <p class="no-script" id="lottery-noscript">
        The numbers below are a worked example. Changing them needs JavaScript, which is off.
      </p>
      <p class="lottery-status">
        <span role="status" id="lottery-status">
          {!waiting && failure === null && shown && <span class="visually-hidden">{settledWords(shown.answers.value)}</span>}
          {waiting && slow === key && <span>The calculator is slow to answer…</span>}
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
      <div class="lottery-main">
        {answers ? <Answer value={answers.value} curve={answers.curve} busy={busy} /> : <Waiting id="lottery-answer" title="Working it out…" />}
        <ChoicesForm
          ready={ready}
          choices={choices}
          texts={texts}
          problems={problems}
          rules={rules}
          value={busy ? null : (answers?.value ?? null)}
          onType={type}
          onLeave={leave}
          onJackpot={jackpot}
          onChoose={choose}
        />
        {answers ? (
          <Curve value={answers.value} curve={answers.curve} alone={answers.alone} busy={busy} />
        ) : (
          <Waiting id="lottery-curve" title="Bigger jackpots, more sharing" tall />
        )}
      </div>
      <div class="lottery-more">
        {answers ? <Tiers rules={answers.rules} value={answers.value} busy={busy} /> : <Waiting id="lottery-tiers" title="What a play can win" />}
        {answers ? <Payout payout={answers.payout} busy={busy} /> : <Waiting id="lottery-payout" title="If you won it alone: cash, or yearly payments" />}
      </div>
      {answers && <Assume answers={answers} withIncome={shown?.withIncome ?? false} year={shown?.year ?? null} busy={busy} />}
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

// In a section's place until its numbers come.
function Waiting({ id, title, tall = false }: { id: string; title: string; tall?: boolean }) {
  return (
    <section class={tall ? "is-waiting lottery-curve" : "is-waiting"} id={id} aria-busy="true">
      <h2>{title}</h2>
      <div class={tall ? "bar tall" : "bar"} aria-hidden="true" />
      <div class="bar" aria-hidden="true" />
      <div class="bar" aria-hidden="true" />
    </section>
  );
}
