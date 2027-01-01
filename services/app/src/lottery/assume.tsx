import type { Answers } from "./load";
import { DEFAULTS } from "./choices";
import { dayText, money, monthText } from "./format";

// What the numbers assume (ADR 0026, sections 6 and 8): there's no "as of" to
// show, since they change only with the rules, the tax year and the estimate.
// `year`: this year, by the server's clock, once it has answered.
export function Assume({ answers, withIncome, year, busy }: { answers: Answers; withIncome: boolean; year: number | null; busy: boolean }) {
  const { rules, value: v, curve } = answers;
  const powerball = v.game === "powerball";
  const past = year !== null && year > v.tax_year;
  return (
    <section class="assume" id="lottery-assume" aria-labelledby="assume-title" aria-busy={busy ? "true" : undefined}>
      <h2 id="assume-title">What these numbers assume</h2>
      <ul>
        <li>
          <strong>The cash value</strong>{" "}
          {v.cash_from === "given"
            ? `is the one under “More choices”, ${money(v.cash)}. The curve works its own out from each jackpot, at ${curve.rate}% a year.`
            : `is worked out from the jackpot, at ${curve.rate}% a year${curve.rate === DEFAULTS.rate ? ", our assumption" : ""}: ${money(v.cash)}.`}{" "}
          The lotteries' own were 41 to 42% of the jackpot on December 30, 2026, which takes a rate of 5.5% or more, so 5% flatters a ticket a
          little.
          {powerball && " At about 3% or less, a play near $1.8 billion would give back slightly more than it costs."}
        </li>
        {curve.fitted_from !== undefined && curve.fitted_to !== undefined && (
          <li>
            <strong>Other tickets</strong> are estimated from the US sales that LottoReport, an unofficial site, lists for{" "}
            {monthText(curve.fitted_from)} to {monthText(curve.fitted_to)}.
            {powerball && " Tickets sold in the UK, which share Powerball's jackpot since July 2026, aren't counted."}
          </li>
        )}
        <li>
          <strong>Picks aren't random.</strong> Some numbers are picked more than others, so real jackpots are shared more often than this says.
        </li>
        <li>
          <strong>The tax</strong> is {v.tax_year}'s federal income tax only, for{" "}
          {v.filing === "joint" ? "a married couple filing jointly" : "one person filing alone"},{" "}
          {withIncome ? "on top of the other income you gave" : "with no other income"}. California doesn't tax California Lottery prizes.
          Losing tickets aren't deducted.
          {past && (
            <span id="lottery-tax-over"> {v.tax_year} is over, and {year}'s tax isn't entered here yet.</span>
          )}
        </li>
        <li>
          <strong>The rules</strong> are {v.name}'s since {dayText(v.first_draw)}, from its official group rules, read {dayText(rules.read_on)}.
        </li>
        <li>
          <strong>This site</strong> isn't affiliated with any lottery, and the lotteries' official rules and results control.
        </li>
      </ul>
    </section>
  );
}
