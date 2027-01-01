// Money given back, as a bar in its parts: the smaller prizes, the jackpot,
// and what isn't given back. The answer's bar (ADR 0026, section 1) and each
// card's (section 12). Its geometry is SVG attributes, which the CSP doesn't
// govern, and it's hidden from assistive technology: the list of its parts,
// beside it, has the amounts.

// The parts for each $1 paid, in thousandths; past it, the bar is the whole
// return, with a mark at what was paid.
export function Bar({ small, jackpot }: { small: number; jackpot: number }) {
  const width = Math.max(1000, small + jackpot);
  return (
    <svg class="dollar" viewBox={`0 0 ${width} 10`} preserveAspectRatio="none" aria-hidden="true">
      <rect class="gone" width={width} height="10" />
      <rect class="small" width={small} height="10" />
      <rect class="jackpot" x={small + 5} width={Math.max(0, jackpot - 5)} height="10" />
      {width > 1000 && <path class="paid" d="M1000 0V10" />}
    </svg>
  );
}

export function Key({ part }: { part: "small" | "jackpot" | "gone" }) {
  return (
    <svg class="key" aria-hidden="true" viewBox="0 0 20 12" preserveAspectRatio="none">
      <rect class={part} x="0.5" y="0.5" width="19" height="11" />
    </svg>
  );
}
