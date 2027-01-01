// How quake watch shows a quake (ADR 0024): its magnitude's size, its
// depth, and its place on the map. Its times are ../when.ts's. Imports
// nothing, so Node's tests run it as it is.

// The map: equirectangular, centered on the Pacific (150°E), from 80°N to
// 60°S, in quarter degrees. tools/quakes-map/land.mjs draws the land on the
// same grid; keep the two in step.
export const MAP = { center: 150, north: 80, south: -60, q: 4 } as const;
export const MAP_VIEW = `0 ${(90 - MAP.north) * MAP.q} ${360 * MAP.q} ${(MAP.north - MAP.south) * MAP.q}`;

export function xy(longitude: number, latitude: number): [x: number, y: number] {
  const x = ((((longitude - MAP.center + 540) % 360) + 360) % 360) * MAP.q;
  return [Math.round(x), Math.round((90 - latitude) * MAP.q)];
}

// A box's outline on the map: one rectangle, or two where it crosses the
// map's edge at 30°W. [x, y, width, height] each.
export function boxRects(box: readonly [number, number, number, number]): [number, number, number, number][] {
  const [south, north, west, east] = box;
  const [x1, y1] = xy(west, north);
  const [x2, y2] = xy(east, south);
  const height = y2 - y1;
  if (x2 > x1) return [[x1, y1, x2 - x1, height]];
  return [
    [x1, y1, 360 * MAP.q - x1, height],
    [0, y1, x2, height],
  ];
}

// A dot's radius, in the map's units: larger for a larger magnitude.
export function radius(magnitude: number | undefined): number {
  if (magnitude === undefined) return 4;
  return Math.round((5 + 3 * Math.max(0, magnitude - 2.5)) * 10) / 10;
}

// The magnitude block's fill, which repeats the number (WCAG 1.4.1): under
// 4.5, 4.5 to 5.9, 6 and up, or none yet.
export function magnitudeSize(magnitude: number | undefined): "s" | "m" | "l" | "none" {
  if (magnitude === undefined) return "none";
  return magnitude < 4.5 ? "s" : magnitude < 6 ? "m" : "l";
}

export function depthText(km: number): string {
  return km < 0 ? `${(-km).toFixed(1)} km above sea level` : `${km.toFixed(1)} km deep`;
}
