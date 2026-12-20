// Draws the world's land as one SVG path for quake watch's map (ADR 0024),
// from Natural Earth's 1:110m land (public domain), as the world-atlas
// package's TopoJSON holds it. Equirectangular, centered on the Pacific
// (150°E), from 80°N to 60°S. Every point is snapped to a quarter degree
// and written as relative integer moves; the viewBox is in quarter degrees,
// so the app places a quake with no library:
//   x = ((longitude - 150 + 540) % 360) * 4,  y = (90 - latitude) * 4
// Run by land.sh, in Docker: node land.mjs <out.svg>
import { readFileSync, writeFileSync } from "node:fs";
import { feature } from "topojson-client";
import { geoEquirectangular, geoPath } from "d3-geo";

// Keep in step with services/app/src/quakes/map.tsx.
const CENTER = 150, NORTH = 80, SOUTH = -60, Q = 4;

const out = process.argv[2];
const topo = JSON.parse(readFileSync("node_modules/world-atlas/land-110m.json", "utf8"));
const land = feature(topo, topo.objects.land);
const projection = geoEquirectangular()
  .rotate([-CENTER, 0])
  .scale(180 / Math.PI)
  .translate([180, 90])
  .clipExtent([[0, 90 - NORTH], [360, 90 - SOUTH]])
  .precision(0.1);

const rings = [];
let ring = null;
geoPath(projection, {
  moveTo(x, y) { ring = [[x, y]]; rings.push(ring); },
  lineTo(x, y) { ring.push([x, y]); },
  closePath() {},
})(land);

let d = "", px = 0, py = 0, dropped = 0;
// A number after a digit needs a space; a minus sign separates itself.
const put = (n) => { d += (n >= 0 && /\d$/.test(d) ? " " : "") + n; };
for (const r of rings) {
  const pts = [];
  for (const [x, y] of r) {
    const p = [Math.round(x * Q), Math.round(y * Q)];
    const last = pts.at(-1);
    if (!last || last[0] !== p[0] || last[1] !== p[1]) pts.push(p);
  }
  if (pts.length > 1 && pts[0][0] === pts.at(-1)[0] && pts[0][1] === pts.at(-1)[1]) pts.pop();
  if (pts.length < 3) { dropped++; continue; }
  d += "m"; put(pts[0][0] - px); put(pts[0][1] - py);
  d += "l";
  let [cx, cy] = pts[0];
  for (const [x, y] of pts.slice(1)) { put(x - cx); put(y - cy); cx = x; cy = y; }
  d += "z";
  [px, py] = pts[0];
}

const view = `0 ${(90 - NORTH) * Q} ${360 * Q} ${(NORTH - SOUTH) * Q}`;
// No fill or stroke: the page's stylesheet colors it through <use>.
const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="${view}">
<!-- Land: Natural Earth 1:110m (public domain, naturalearthdata.com), via world-atlas 2.0.2.
     Drawn by tools/quakes-map for quake watch's map (ADR 0024); don't edit by hand. -->
<path id="land" d="${d}"/>
</svg>
`;
writeFileSync(out, svg);
console.log(`${out}: ${Buffer.byteLength(svg)} bytes, ${rings.length - dropped} rings (${dropped} too small to keep)`);
