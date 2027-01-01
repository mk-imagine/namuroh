import type { Quake } from "../contract/quakes";
import { agoText, whenText } from "../when";
import { depthText, magnitudeSize } from "./format";

// One quake: its magnitude block, its place as the link to USGS's page for
// it, when (relative, then absolute in the visitor's timezone) and how deep.
// The contract promises an https URL (ADR 0024), so it's linked as it is.
export function QuakeRow({ quake: q, nowMs, onCurrent }: { quake: Quake; nowMs: number; onCurrent: (id: string | null) => void }) {
  const on = () => onCurrent(q.id);
  const off = () => onCurrent(null);
  return (
    <li class="quake" data-id={q.id} onMouseEnter={on} onMouseLeave={off}>
      <span class="mag" data-size={magnitudeSize(q.magnitude)}>
        {q.magnitude === undefined ? (
          <>
            <span class="mag-value" aria-hidden="true">–</span>
            <span class="visually-hidden">No magnitude yet</span>
          </>
        ) : (
          <>
            <span class="visually-hidden">Magnitude </span>
            <span class="mag-value">{q.magnitude.toFixed(1)}</span>
          </>
        )}
        {q.magnitude_type && (
          <span class="mag-type">
            <span class="visually-hidden">, type </span>
            {q.magnitude_type}
          </span>
        )}
      </span>
      <a class="quake-where" id={`q-${q.id}`} href={q.url} onFocus={on} onBlur={off}>
        {q.place ?? `Event ${q.id}`}
        <span class="visually-hidden">, on USGS's site</span>
        <span class="ext" aria-hidden="true">↗</span>
      </a>
      <span class="quake-facts">
        <span class="quake-when">
          <span class="quake-ago">{agoText(q.time, nowMs)}</span>
          <time class="quake-time" dateTime={q.time}>{whenText(q.time)}</time>
        </span>
        <span class="quake-depth">{depthText(q.depth_km)}</span>
      </span>
    </li>
  );
}

// Placeholder rows while the list loads, the pre-rendered file's among them.
export function SkeletonRows({ count = 8 }: { count?: number }) {
  return (
    <>
      {Array.from({ length: count }, (_, i) => (
        <li key={i} class="quake is-skeleton" aria-hidden="true">
          <span class="mag" data-size="s" />
          <span class="quake-where"><span class="bar" /></span>
          <span class="quake-facts"><span class="bar" /></span>
        </li>
      ))}
    </>
  );
}
