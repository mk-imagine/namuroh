// Quake watch's filters (ADR 0024): the names the screen's address uses,
// /quakes?region=alaska&min_magnitude=2.5&period=week, and the query they
// send to GET /api/quakes/recent, in the contract's own parameters. No
// filter needs a change to the contract. Every number sent comes from a
// list here or is computed, never typed in, so each is a plain JSON number
// (ADR 0008). Imports nothing, so Node's tests run it as it is.

// A box, as the contract reads one: south, north, west, east, in degrees.
// A west edge above the east one crosses the antimeridian.
export type Box = readonly [south: number, north: number, west: number, east: number];

export interface Region {
  id: string;
  name: string;
  box: Box | null;
}

// Named regions as rough boxes, drawn on the map when chosen, so their
// edges show. "" is the default: worldwide, no box.
export const REGIONS: readonly Region[] = [
  { id: "", name: "Worldwide", box: null },
  { id: "alaska", name: "Alaska and the Aleutians", box: [50, 72, 165, -129] },
  { id: "california", name: "California and Nevada", box: [32, 42.5, -125.5, -114] },
  { id: "hawaii", name: "Hawaii", box: [18, 23, -161, -154] },
  { id: "mexico-central-america", name: "Mexico and Central America", box: [7, 33, -118, -77] },
  { id: "caribbean", name: "The Caribbean", box: [9, 28, -86, -59] },
  { id: "south-america", name: "South America", box: [-56, 13, -82, -34] },
  { id: "japan", name: "Japan", box: [24, 46, 122, 150] },
  { id: "kamchatka-kurils", name: "Kamchatka and the Kurils", box: [44, 62, 150, 170] },
  { id: "indonesia-philippines", name: "Indonesia and the Philippines", box: [-11, 21, 94, 142] },
  { id: "southwest-pacific", name: "Southwest Pacific", box: [-32, 0, 142, -170] },
  { id: "new-zealand", name: "New Zealand", box: [-48, -33, 165, 180] },
  { id: "mediterranean-middle-east", name: "Mediterranean and the Middle East", box: [28, 47, -10, 63] },
  { id: "south-central-asia", name: "South and Central Asia", box: [22, 45, 60, 105] },
];

// The feed holds 2.5 and up. USGS reports quakes from 4.5 worldwide; below
// that, its feed is mostly the United States', so the list starts at 4.5.
export const MAGNITUDES: readonly { value: string; label: string }[] = [
  { value: "2.5", label: "All (2.5 and up)" },
  { value: "3", label: "3 and up" },
  { value: "4", label: "4 and up" },
  { value: "4.5", label: "4.5 and up" },
  { value: "5", label: "5 and up" },
  { value: "6", label: "6 and up" },
  { value: "7", label: "7 and up" },
];
export const DEFAULT_MAGNITUDE = "4.5";

export const PERIODS: readonly { id: string; label: string; hours: number }[] = [
  { id: "day", label: "Past day", hours: 24 },
  { id: "week", label: "Past 7 days", hours: 7 * 24 },
  { id: "month", label: "Past 30 days", hours: 30 * 24 },
];
export const DEFAULT_PERIOD = "day";

// The screen's page: 50 quakes, then Show more by the answer's cursor.
export const PAGE_SIZE = 50;

export interface Filters {
  region: string;
  magnitude: string;
  period: string;
}

export const DEFAULTS: Filters = { region: "", magnitude: DEFAULT_MAGNITUDE, period: DEFAULT_PERIOD };

const NAMES = { region: "region", magnitude: "min_magnitude", period: "period" } as const;

// The address's filters. A value the lists don't offer falls back to its
// default, and is named in `unknown`, so the screen can say so.
export function readFilters(query: Record<string, string | undefined>): { filters: Filters; unknown: string[] } {
  const unknown: string[] = [];
  const pick = (key: keyof Filters, offered: readonly string[]) => {
    const v = query[NAMES[key]];
    if (v === undefined || v === "") return DEFAULTS[key];
    if (offered.includes(v)) return v;
    unknown.push(NAMES[key]);
    return DEFAULTS[key];
  };
  const filters = {
    region: pick("region", REGIONS.map((r) => r.id)),
    magnitude: pick("magnitude", MAGNITUDES.map((m) => m.value)),
    period: pick("period", PERIODS.map((p) => p.id)),
  };
  return { filters, unknown };
}

// The screen's address for these filters, defaults left out.
export function filtersHref(f: Filters): string {
  const q = new URLSearchParams();
  for (const key of ["region", "magnitude", "period"] as const) {
    if (f[key] !== DEFAULTS[key]) q.set(NAMES[key], f[key]);
  }
  const s = q.toString();
  return s ? `/quakes?${s}` : "/quakes";
}

export const regionOf = (id: string): Region => REGIONS.find((r) => r.id === id) ?? REGIONS[0]!;
export const periodOf = (id: string) => PERIODS.find((p) => p.id === id) ?? PERIODS[0]!;

// "now" less the period, rounded down to the minute: requests within a
// minute ask the same, so they share the answer's 60-second cache.
export function since(nowMs: number, period: string): string {
  const ms = Math.floor(nowMs / 60_000) * 60_000 - periodOf(period).hours * 3_600_000;
  return new Date(ms).toISOString().replace(".000Z", "Z");
}

// GET /api/quakes/recent for these filters, at nowMs (the server's clock as
// best known), from the cursor if one is given.
export function recentPath(f: Filters, nowMs: number, cursor?: string): string {
  const q = new URLSearchParams();
  q.set("min_magnitude", f.magnitude);
  const box = regionOf(f.region).box;
  if (box) {
    const [south, north, west, east] = box;
    q.set("min_latitude", String(south));
    q.set("max_latitude", String(north));
    q.set("min_longitude", String(west));
    q.set("max_longitude", String(east));
  }
  q.set("since", since(nowMs, f.period));
  q.set("limit", String(PAGE_SIZE));
  if (cursor) q.set("cursor", cursor);
  return `/api/quakes/recent?${q}`;
}
