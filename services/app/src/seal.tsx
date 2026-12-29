import { CUTS, FIELD, NOTCHES, RINGS, SPECKS } from "./seal-drawing";
import "./seal.css";

// The site's seal (ADR 0023): 나무로인, cut as paper from a red field and
// carved by hand, drawn by tools/seal/draw.py. Inline, so it arrives with
// the page, scripts off too; seal.css colors it from the tokens, the night's
// included. Decoration: the brand link's name follows it.
export function Seal() {
  return (
    <svg class="seal" aria-hidden="true" viewBox="0 0 1000 1000">
      <path class="seal-field" d={FIELD} />
      <g class="seal-cut">
        <path d={CUTS} />
        <path fill-rule="evenodd" d={RINGS} />
        {SPECKS.map(([cx, cy, r]) => (
          <circle cx={cx} cy={cy} r={r} />
        ))}
      </g>
      <path class="seal-field" d={NOTCHES} />
    </svg>
  );
}
