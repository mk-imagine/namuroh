import { useEffect, useState } from "preact/hooks";
import type { Curve as CurveAnswer, Value } from "../contract/lottery";
import { cents, count, money, percent } from "./format";
import { at, caption, curveLabel, height, lines, nearest, readout, scale, type Scale, steps, WIDTH, x, X_TICKS, y } from "./plot";

const IN_WORDS = [100_000_000, 500_000_000, 1_000_000_000, 1_500_000_000, 2_000_000_000];

// The curve (ADR 0026, section 3): what a dollar gives back over the
// jackpot, with others playing, as estimated, and if no one else played. An
// inline SVG from this app's own parts: it stretches to the plot, and its
// lines keep their thickness. Its labels are HTML, in grids of equal steps,
// so they keep their size and need no style attribute. A pointer or a tap
// shows a point's values; the table holds them for everyone, so the plot
// takes no focus.
export function Curve({ value, curve, alone, busy }: { value: Value; curve: CurveAnswer; alone: CurveAnswer; busy: boolean }) {
  const [pointed, setPointed] = useState<number | null>(null);
  // A tap's point stays until the next one, here or elsewhere: a finger
  // lifted "leaves" at once.
  useEffect(() => {
    if (pointed === null) return;
    const away = (e: PointerEvent) => {
      if (!(e.target as Element | null)?.closest?.("#lottery-plot")) setPointed(null);
    };
    document.addEventListener("pointerdown", away);
    return () => document.removeEventListener("pointerdown", away);
  }, [pointed === null]);
  const point = (e: PointerEvent) => {
    const box = (e.currentTarget as Element).getBoundingClientRect();
    setPointed(nearest(curve, (e.clientX - box.left) / box.width));
  };

  const chosen = at(alone, value.jackpot);
  const back = value.total.per_dollar_after_tax;
  const s = scale([...curve.points, ...alone.points].map((p) => p.per_dollar_after_tax).concat(chosen ? back : []));
  const d = lines(s, curve, alone);
  const [p, q] = pointed === null ? [] : [curve.points[pointed], alone.points[pointed]];
  const marks =
    p && q
      ? { jackpot: p.jackpot, others: p.per_dollar_after_tax, alone: q.per_dollar_after_tax }
      : chosen && { jackpot: value.jackpot, others: back, alone: chosen.per_dollar_after_tax };
  const said = readout(value, curve, alone, pointed);
  return (
    <section class="lottery-curve" id="lottery-curve" aria-labelledby="curve-title" aria-busy={busy ? "true" : undefined}>
      <h2 id="curve-title">Bigger jackpots, more sharing</h2>
      <ul class="keys plot-keys">
        <li><LineKey line="others" /> With other people playing, as we estimate</li>
        <li><LineKey line="alone" /> If no one else played</li>
      </ul>
      <p class="readout" id="lottery-readout">
        <strong>At {said.at}:</strong> {said.says}
      </p>
      <figure>
        <div class="plot">
          <div class="plot-y" aria-hidden="true">
            {steps(s).map((v) => <span key={v}>{axis(v)}</span>)}
          </div>
          <div
            class="plot-area"
            id="lottery-plot"
            onPointerDown={point}
            onPointerMove={point}
            onPointerLeave={(e) => e.pointerType !== "touch" && setPointed(null)}
          >
            <svg viewBox={`0 0 ${WIDTH} ${height(s)}`} preserveAspectRatio="none" role="img" aria-label={curveLabel(curve, alone)}>
              {steps(s).map((v) => v !== 1 && <path key={v} class="grid" d={`M0 ${y(s, v)}H${WIDTH}`} />)}
              <path class="grid zero" d={`M0 ${height(s)}H${WIDTH}`} />
              <path class="gap-shared" d={d.gap} />
              <path class="even" d={`M0 ${y(s, 1)}H${WIDTH}`} />
              <path class="line alone" d={d.alone} />
              {d.known && <path class="line others" d={d.known} />}
              {d.beyond && <path class="line others beyond" d={d.beyond} />}
              {marks && (
                <g class="marks">
                  <path class="at" d={`M${x(marks.jackpot)} 0V${height(s)}`} />
                  <Dot s={s} jackpot={marks.jackpot} back={marks.alone} line="alone" />
                  <Dot s={s} jackpot={marks.jackpot} back={marks.others} line="others" />
                </g>
              )}
            </svg>
            <div class="plot-even" aria-hidden="true">
              {/* In the step above the $1 line, at its foot. */}
              {steps(s).map((v) => <span key={v}>{Math.abs(v - s.step - 1) < 1e-9 && "$1: what you paid"}</span>)}
            </div>
          </div>
          <div class="plot-x" aria-hidden="true">
            {X_TICKS.map((t) => <span key={t}>{t === 0 ? "0" : t < 1000 ? `$${t}M` : `$${t / 1000}B`}</span>)}
          </div>
          <div class="plot-title" aria-hidden="true">Advertised jackpot</div>
        </div>
        <figcaption>{caption(curve, alone).join(" ")}</figcaption>
      </figure>
      <table class="numbers curve-table">
        <caption>The same, in numbers</caption>
        <thead>
          <tr>
            <th scope="col">Jackpot</th>
            <th scope="col">Other tickets, millions</th>
            <th scope="col">Chance of sharing</th>
            <th scope="col">Back if no one else played</th>
            <th scope="col">Back with others playing</th>
          </tr>
        </thead>
        <tbody>
          {IN_WORDS.map((jackpot) => {
            const [p, q] = [at(curve, jackpot), at(alone, jackpot)];
            if (!p || !q) return null;
            return (
              <tr key={jackpot} class={jackpot === value.jackpot ? "is-chosen" : undefined}>
                <th scope="row">{money(jackpot)}</th>
                <td>{count(p.tickets).replace(" million", "")}</td>
                <td>{percent(p.shared_chance)}</td>
                <td>{cents(q.per_dollar_after_tax)}</td>
                <td class="strong">{cents(p.per_dollar_after_tax)}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </section>
  );
}

// "$1.25", "$1", "75¢".
const axis = (v: number) => (Number.isInteger(v) ? `$${v}` : cents(v));

// A round dot, whatever the plot's stretch: a line of no length, with a round
// end.
function Dot({ s, jackpot, back, line }: { s: Scale; jackpot: number; back: number; line: "others" | "alone" }) {
  const d = `M${x(jackpot)} ${y(s, back)}h0`;
  return (
    <>
      <path class="dot-ring" d={d} />
      <path class={`dot ${line}`} d={d} />
    </>
  );
}

function LineKey({ line }: { line: "others" | "alone" }) {
  return (
    <svg class="key" aria-hidden="true" viewBox="0 0 28 12">
      <path class={`line ${line}`} d="M2 6H26" />
    </svg>
  );
}
