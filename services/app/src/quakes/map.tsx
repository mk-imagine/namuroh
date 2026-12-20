import type { Quake } from "../contract/quakes";
import type { Box } from "./filters";
import { boxRects, MAP, MAP_VIEW, magnitudeSize, radius, xy } from "./format";
// Natural Earth's 1:110m land (public domain), drawn by tools/quakes-map: a
// hashed file of the site's own, which the CSP allows, referred to by <use>,
// so this stylesheet colors it and neither the script nor the HTML carries it.
import land from "./land.svg?no-inline";

// The map beside the list (ADR 0024): the land, the chosen region's box, and
// a dot for each quake listed, sized by magnitude. Geometry is SVG
// attributes, which the CSP doesn't govern; colors are classes. The dots
// take no focus: the list is the map's accessible equivalent.
export function QuakeMap({ quakes, box, current, label }: { quakes: Quake[] | null; box: Box | null; current: string | null; label: string }) {
  const top = (90 - MAP.north) * MAP.q;
  const width = 360 * MAP.q;
  const height = (MAP.north - MAP.south) * MAP.q;
  // The large first, so the small stay visible on top of them.
  const dots = quakes ? [...quakes].sort((a, b) => (b.magnitude ?? 0) - (a.magnitude ?? 0)) : [];
  const now = quakes?.find((q) => q.id === current);
  return (
    <figure class="quakes-map" id="quakes-map">
      <svg class="map" viewBox={MAP_VIEW} role="img" aria-labelledby="map-label">
        <title id="map-label">{label}</title>
        <rect class="sea" x="0" y={top} width={width} height={height} />
        <use class="land" href={`${land}#land`} />
        <line class="equator" x1="0" y1={90 * MAP.q} x2={width} y2={90 * MAP.q} />
        {box && boxRects(box).map(([x, y, w, h]) => <rect key={x} class="region" x={x} y={y} width={w} height={h} />)}
        {quakes && (
          <g class="dots">
            {dots.map((q) => {
              const [x, y] = xy(q.longitude, q.latitude);
              return (
                <circle
                  key={q.id}
                  class={q.id === current ? "dot is-current" : "dot"}
                  data-size={magnitudeSize(q.magnitude)}
                  data-id={q.id}
                  cx={x}
                  cy={y}
                  r={radius(q.magnitude)}
                />
              );
            })}
          </g>
        )}
        {now && <circle class="dot-ring" cx={xy(now.longitude, now.latitude)[0]} cy={xy(now.longitude, now.latitude)[1]} r={radius(now.magnitude) + 9} />}
      </svg>
      <figcaption>
        Each dot is a quake, larger for a larger magnitude. Centered on the Pacific, 80°N to 60°S. Map data: Natural Earth.
      </figcaption>
    </figure>
  );
}

// The map's text equivalent, in one sentence.
export function mapLabel(quakes: Quake[]): string {
  if (!quakes.length) return "Map: no quakes to show.";
  const big = quakes.reduce((a, b) => ((b.magnitude ?? -9) > (a.magnitude ?? -9) ? b : a));
  const n = quakes.length === 1 ? "the quake listed" : `the ${quakes.length} quakes listed`;
  const m = big.magnitude === undefined ? "no magnitude yet" : `magnitude ${big.magnitude.toFixed(1)}`;
  return `Map of ${n}. The largest: ${m}, ${big.place ?? big.id}.`;
}
