import type { Curve, Value } from "../contract/lottery";
import { cents, count, money, percent, tenths } from "./format";
import { backWords, ticketsWords, whyAbove } from "./words";

// The answer (ADR 0026, section 1): what a dollar gives back, as one large
// figure and a bar of the dollar in its parts, then what it depends on. The
// bar's geometry is SVG attributes, which the CSP doesn't govern.
export function Answer({ value: v, curve, busy }: { value: Value; curve: Curve; busy: boolean }) {
  const jackpot = v.tiers.find((t) => t.rank === 1);
  const back = v.total.per_dollar_after_tax;
  const fromJackpot = jackpot?.returns.per_dollar_after_tax ?? 0;
  const fromSmall = v.set_prizes.per_dollar_after_tax;
  // The parts as shown, so they add up to the dollar; past it, the bar is
  // the whole return, with a mark at the dollar paid.
  const [small, big] = [fromSmall, fromJackpot].map((x) => Math.round(x * 1000)) as [number, number];
  const lost = 1000 - small - big;
  const width = Math.max(1000, small + big);
  const nothing = 1 - v.tiers.reduce((sum, t) => sum + 1 / t.odds, 0);
  const tickets = ticketsWords(v);
  const why = whyAbove(v, curve);
  return (
    <section id="lottery-answer" aria-labelledby="answer-title" aria-busy={busy ? "true" : undefined}>
      <h2 id="answer-title">
        {v.name}, at a {money(v.jackpot)} jackpot
      </h2>
      <p class="back">
        <span class="back-value" id="lottery-back">{cents(back)}</span> <span class="back-words">{backWords(v)}</span>
      </p>
      {why && <p id="lottery-why">{why}</p>}
      <svg class="dollar" viewBox={`0 0 ${width} 10`} preserveAspectRatio="none" aria-hidden="true">
        <rect class="gone" width={width} height="10" />
        <rect class="small" width={small} height="10" />
        <rect class="jackpot" x={small + 5} width={Math.max(0, big - 5)} height="10" />
        {lost < 0 && <path class="paid" d="M1000 0V10" />}
      </svg>
      <ul class="keys">
        <li><Key part="small" /> Smaller prizes: {tenths(small / 1000)}</li>
        <li><Key part="jackpot" /> The jackpot: {tenths(big / 1000)}</li>
        {lost >= 0 ? (
          <li><Key part="gone" /> Not given back: {tenths(lost / 1000)}</li>
        ) : (
          <li>More than the $1 paid: {tenths(-lost / 1000)}</li>
        )}
      </ul>
      {jackpot && (
        <p>
          {fromJackpot > fromSmall ? "Most" : "The smaller part"} of that average is the jackpot, which 1 play in {count(jackpot.odds)} wins. About{" "}
          {Math.round(nothing * 100)} plays in 100 win nothing.
        </p>
      )}
      <dl class="facts">
        <div>
          <dt>Other tickets</dt>
          <dd id="lottery-tickets">
            {tickets.number}
            {tickets.note && <span class="note">{tickets.note}</span>}
          </dd>
        </div>
        <div>
          <dt>If you won</dt>
          <dd>{percent(v.shared_chance)} chance of sharing the jackpot</dd>
        </div>
        <div>
          <dt>Before tax</dt>
          <dd>{cents(v.total.per_dollar_before_tax)} back for every $1</dd>
        </div>
      </dl>
    </section>
  );
}

function Key({ part }: { part: "small" | "jackpot" | "gone" }) {
  return (
    <svg class="key" aria-hidden="true" viewBox="0 0 20 12" preserveAspectRatio="none">
      <rect class={part} x="0.5" y="0.5" width="19" height="11" />
    </svg>
  );
}
