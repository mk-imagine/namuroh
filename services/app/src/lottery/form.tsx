import type { ComponentChildren } from "preact";
import type { Game, Value } from "../contract/lottery";
import { type Choices, type Chosen, DEFAULTS, type Field, FILINGS, GAMES, JACKPOTS, type Problems, RATES, readTyped, showTyped, type Texts } from "./choices";
import { dollars, exactly, money } from "./format";
import { optionName, SOLD_WORDS } from "./words";

export interface FormProps {
  ready: boolean; // false in the file and the first render: disabled
  choices: Choices;
  texts: Texts;
  problems: Problems;
  rules: Game | null; // the game's rules, once they've come: the option is theirs
  value: Value | null; // for the numbers an empty field stands for
  // The game's current jackpot, first of the buttons, and whether it's the one
  // chosen; "blank" keeps its place; null when there's none.
  now: { words: string; chosen: boolean } | "blank" | null;
  onType: (field: Field, text: string) => void;
  onLeave: (field: Field, text: string) => void; // Enter, or leaving a changed field
  onJackpot: (dollars: number) => void;
  onNow: () => void;
  onChoose: (chosen: Chosen) => void;
}

// The choices (ADR 0026, section 2): the game and the jackpot at once, the
// rest under "More choices", a <details>, which opens with no script of its
// own. No control has a name, so a form the browser sent itself would carry
// nothing, the other income least of all.
export function ChoicesForm(p: FormProps) {
  const { choices: c, ready } = p;
  const option = p.rules?.options.find((o) => !o.included);
  const jackpot = readTyped("jackpot", p.texts.jackpot);
  const v = p.value;
  const now = p.now === "blank" ? null : p.now;
  const stands = (field: "tickets" | "cash", n: number) => showTyped(field, Number(n.toPrecision(3)));
  const more = [option && optionName(option.option)].filter(Boolean).map((name) => `, ${name}`);
  return (
    <form class="lottery-form needs-script" id="lottery-form" aria-label="Your choices" onSubmit={(e) => e.preventDefault()}>
      <p class="field">
        <label for="f-game">Game</label>
        <select id="f-game" value={c.game} disabled={!ready} onChange={(e) => p.onChoose({ game: e.currentTarget.value })}>
          {GAMES.map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}
        </select>
      </p>
      <Typed {...p} field="jackpot" label="Advertised jackpot, in millions of dollars">
        {jackpot.ok && jackpot.value !== null ? `That's ${exactly(jackpot.value)}.` : "1,000 million is $1 billion."}
      </Typed>
      <div class="picks" role="group" aria-label="Jackpots to try">
        {p.now && (
          <button
            id="lottery-pick-now"
            class={now ? undefined : "is-blank"}
            type="button"
            disabled={!ready || !now}
            aria-pressed={now?.chosen ? "true" : "false"}
            onClick={p.onNow}
          >
            {now?.words ?? "\u00a0"}
          </button>
        )}
        {JACKPOTS.map((j) => (
          <button
            key={j}
            type="button"
            disabled={!ready}
            aria-pressed={ready && j === c.jackpot ? "true" : "false"}
            onClick={() => p.onJackpot(j)}
          >
            {money(j)}
          </button>
        ))}
      </div>
      <details id="lottery-more">
        <summary>More choices: tickets, cash value, taxes{more}</summary>
        <div class="more-fields">
          <Typed {...p} field="tickets" label="Other tickets in the draw, in millions" placeholder={v && v.tickets_from === "estimated" ? stands("tickets", v.tickets) : ""}>
            Empty: our estimate for the jackpot. 0: no one else plays.
          </Typed>
          <Typed {...p} field="cash" label="Cash value, in millions of dollars" placeholder={v && v.cash_from === "computed" ? stands("cash", v.cash) : ""}>
            Lotteries advertise it beside the jackpot, and it goes with it: another jackpot clears it. Empty: worked out at the rate below.
          </Typed>
          <div class="field">
            <label for="f-rate">Interest rate, a year</label>
            <select id="f-rate" value={String(c.rate)} disabled={!ready} aria-describedby="h-rate" onChange={(e) => p.onChoose({ rate: Number(e.currentTarget.value) })}>
              {RATES.map((r) => <option key={r} value={String(r)}>{r}%{r === DEFAULTS.rate && " (our assumption)"}</option>)}
            </select>
            <span class="hint" id="h-rate">
              What money earns while the yearly payments wait.{" "}
              {c.cash === null
                ? "A lower rate means a larger cash value."
                : "With a cash value above, it changes only the curve, and what the payments are worth today."}
            </span>
          </div>
          <div class="field">
            <label for="f-filing">Tax filing</label>
            <select id="f-filing" value={c.filing} disabled={!ready} onChange={(e) => p.onChoose({ filing: e.currentTarget.value as Choices["filing"] })}>
              {FILINGS.map((f) => <option key={f.id} value={f.id}>{f.label}</option>)}
            </select>
          </div>
          <Typed {...p} field="income" label="Your other taxable income, a year" placeholder="0">
            Used for the tax alone. It's sent to the calculator and not kept, and it stays out of this page's address, so a link you share
            doesn't carry it.
          </Typed>
          {option && (
            <div class="field">
              <span class="check">
                <input
                  id="f-option"
                  type="checkbox"
                  checked={c.option === option.option}
                  disabled={!ready}
                  aria-describedby="h-option"
                  onChange={(e) => p.onChoose({ option: e.currentTarget.checked ? option.option : null })}
                />
                <label for="f-option">Add {optionName(option.option)}, {dollars(option.price)} more a play</label>
              </span>
              <span class="hint" id="h-option">{SOLD_WORDS[option.sold_in_california]}</span>
            </div>
          )}
        </div>
      </details>
    </form>
  );
}

// A number that's typed: its unit beside it, a line on what it is, and what's
// wrong with it, tied to the field. autocomplete="off" also keeps the browser
// from restoring the text after a reload.
function Typed(p: FormProps & { field: Field; label: string; placeholder?: string; children: ComponentChildren }) {
  const { field, ready } = p;
  const problem = p.problems[field];
  const millions = field !== "income";
  const typed = (e: Event) => (e.currentTarget as HTMLInputElement).value;
  return (
    <div class="field">
      <label for={`f-${field}`}>{p.label}</label>
      <span class="unit">
        {!millions && <span>$</span>}
        <input
          id={`f-${field}`}
          type="text"
          inputMode={millions ? "decimal" : "numeric"}
          autocomplete="off"
          value={p.texts[field]}
          placeholder={p.placeholder || undefined}
          disabled={!ready}
          aria-invalid={problem ? "true" : undefined}
          aria-describedby={problem ? `p-${field} h-${field}` : `h-${field}`}
          onInput={(e) => p.onType(field, typed(e))}
          onChange={(e) => p.onLeave(field, typed(e))}
          onKeyDown={(e) => e.key === "Enter" && p.onLeave(field, typed(e))}
        />
        {millions && <span>million</span>}
      </span>
      {problem && <span class="problem" id={`p-${field}`}>{problem}</span>}
      <span class="hint" id={`h-${field}`}>{p.children}</span>
    </div>
  );
}
