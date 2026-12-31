import type { Game, Payout as PayoutAnswer, Value } from "../contract/lottery";
import { gameOf } from "./choices";
import { dollars, exactly, inMillions, money, odds, tenths } from "./format";
import { multiplierWords, payoutWords } from "./words";

// The tiers (ADR 0026, section 4): four columns at 390 px, the last the one
// that matters.
export function Tiers({ rules, value: v, busy }: { rules: Game; value: Value; busy: boolean }) {
  const special = gameOf(v.game).special;
  const multiplied = multiplierWords(rules, v);
  return (
    <section id="lottery-tiers" aria-labelledby="tiers-title" aria-busy={busy ? "true" : undefined}>
      <h2 id="tiers-title">What a {dollars(v.price)} play can win</h2>
      <table class="numbers tiers-table">
        <caption>
          Prizes {v.prizes_apply}, before tax. In California, every prize but the jackpot comes from a pool, so it differs.
          {multiplied && ` ${multiplied}`}
        </caption>
        <thead>
          <tr>
            <th scope="col">Match</th>
            <th scope="col">Prize</th>
            <th scope="col">Odds, 1 in</th>
            <th scope="col">Back per $1, after tax</th>
          </tr>
        </thead>
        <tbody>
          {v.tiers.map((t) => (
            <tr key={t.rank}>
              <th scope="row">{!t.special ? t.white : t.white === 0 ? special : `${t.white} + ${special}`}</th>
              <td>{t.prize === undefined ? "Jackpot" : exactly(t.prize)}</td>
              <td>{odds(t.odds)}</td>
              <td>{tenths(t.returns.per_dollar_after_tax)}</td>
            </tr>
          ))}
        </tbody>
        <tfoot>
          <tr>
            <th scope="row" colSpan={3}>All of them</th>
            <td>{tenths(v.total.per_dollar_after_tax)}</td>
          </tr>
        </tfoot>
      </table>
    </section>
  );
}

// Cash now, or the yearly payments, for one winner.
export function Payout({ payout: p, busy }: { payout: PayoutAnswer; busy: boolean }) {
  const yearly = p.annuity.payments;
  const n = yearly.length;
  const [first, last] = [yearly[0]!, yearly.at(-1)!];
  // Four columns fit a phone: in millions, once a payment is at least one.
  const large = first.gross >= 1e6;
  const each = large ? inMillions : dollars;
  return (
    <section id="lottery-payout" aria-labelledby="payout-title" aria-busy={busy ? "true" : undefined}>
      <h2 id="payout-title">If you won it alone: cash, or {n} payments</h2>
      <table class="numbers payout-table">
        <caption>
          A {money(p.jackpot)} jackpot, one winner, {p.tax_year}'s federal tax
        </caption>
        <thead>
          <tr>
            <th scope="col"><span class="visually-hidden">Amount</span></th>
            <th scope="col">Cash now</th>
            <th scope="col">{n} yearly payments</th>
          </tr>
        </thead>
        <tbody>
          <tr>
            <th scope="row">Before tax</th>
            <td>{money(p.lump_sum.gross)}</td>
            <td>{money(p.annuity.gross)}</td>
          </tr>
          <tr>
            <th scope="row">Federal tax</th>
            <td>{money(p.lump_sum.tax)}</td>
            <td>{money(p.annuity.tax)}</td>
          </tr>
          <tr class="is-chosen">
            <th scope="row">You keep</th>
            <td>{money(p.lump_sum.net)}</td>
            <td>{money(p.annuity.net)}</td>
          </tr>
          <tr class="words">
            <th scope="row">When</th>
            <td>All at once</td>
            <td>
              Yearly: <span class="whole">{money(first.net)}</span>, rising to <span class="whole">{money(last.net)}</span>
            </td>
          </tr>
          <tr>
            <th scope="row">Worth today, at {p.rate}% a year</th>
            <td>{money(p.lump_sum.net)}</td>
            <td>{money(p.annuity.net_present_value)}</td>
          </tr>
        </tbody>
      </table>
      <p>
        The advertised jackpot is the {n} payments added up. They come to more because the money earns interest while you wait.
      </p>
      <p id="lottery-tie">{payoutWords(p)}</p>
      <details id="lottery-payments">
        <summary>All {n} payments</summary>
        <table class="numbers payments-table">
          {large && <caption>In millions of dollars</caption>}
          <thead>
            <tr>
              <th scope="col">Year</th>
              <th scope="col">Payment</th>
              <th scope="col">Tax</th>
              <th scope="col">You keep</th>
            </tr>
          </thead>
          <tbody>
            {yearly.map((y) => (
              <tr key={y.number}>
                <th scope="row">{y.number}</th>
                <td>{each(y.gross)}</td>
                <td>{each(y.tax)}</td>
                <td>{each(y.net)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </section>
  );
}
