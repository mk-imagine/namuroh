// Quake watch's filters and formatting (src/quakes/, ADR 0024), which import
// nothing, so Node runs them as they are. The contract's query limits come
// from the contract the build generated its types from (QUAKES_CONTRACT,
// /contracts/quakes.json in the test stage).
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { describe, it } from "node:test";
import {
  DEFAULTS,
  filtersHref,
  MAGNITUDES,
  PAGE_SIZE,
  PERIODS,
  readFilters,
  recentPath,
  REGIONS,
  since,
} from "../src/quakes/filters.ts";
import { boxRects, depthText, magnitudeSize, radius, xy } from "../src/quakes/format.ts";
import { agoText } from "../src/when.ts";

const contract = JSON.parse(readFileSync(process.env.QUAKES_CONTRACT ?? "/contracts/quakes.json", "utf8"));
const query = contract.$defs.QuakeQuery.properties;
const NOW = Date.parse("2026-12-20T22:50:31.123Z");
const params = (path: string) => Object.fromEntries(new URL(path, "https://namuroh.test").searchParams);

describe("the filters' lists", () => {
  it("offer only what the contract's query accepts", () => {
    for (const r of REGIONS) {
      if (!r.box) continue;
      const [south, north, west, east] = r.box;
      for (const [name, v] of [["min_latitude", south], ["max_latitude", north], ["min_longitude", west], ["max_longitude", east]] as const) {
        assert.ok(v >= query[name].minimum && v <= query[name].maximum, `${r.id} ${name} ${v}`);
      }
      assert.ok(south < north, r.id);
    }
    for (const m of MAGNITUDES) {
      const v = Number(m.value);
      assert.ok(v >= query.min_magnitude.minimum && v <= query.min_magnitude.maximum, m.value);
    }
    assert.ok(PAGE_SIZE <= query.limit.maximum);
  });

  it("have one name each, the default first", () => {
    for (const ids of [REGIONS.map((r) => r.id), MAGNITUDES.map((m) => m.value), PERIODS.map((p) => p.id)]) {
      assert.equal(new Set(ids).size, ids.length);
    }
    assert.equal(REGIONS[0]!.box, null);
    assert.equal(REGIONS.length, 14);
    assert.deepEqual(DEFAULTS, { region: "", magnitude: "4.5", period: "day" });
  });
});

describe("the request for the filters", () => {
  it("is 4.5 and up worldwide in the past day by default, from the minute", () => {
    assert.equal(recentPath(DEFAULTS, NOW), "/api/quakes/recent?min_magnitude=4.5&since=2026-12-19T22%3A50%3A00Z&limit=50");
  });

  it("sends a region as the contract's box, across the antimeridian too", () => {
    const p = params(recentPath({ ...DEFAULTS, region: "alaska" }, NOW));
    assert.deepEqual([p.min_latitude, p.max_latitude, p.min_longitude, p.max_longitude], ["50", "72", "165", "-129"]);
    assert.ok(Number(p.min_longitude) > Number(p.max_longitude), "Alaska's box crosses the antimeridian");
    assert.equal(params(recentPath({ ...DEFAULTS, region: "california" }, NOW)).min_longitude, "-125.5");
  });

  it("sends All as 2.5, the feed's own floor, and each period as since", () => {
    assert.equal(params(recentPath({ ...DEFAULTS, magnitude: "2.5" }, NOW)).min_magnitude, "2.5");
    assert.equal(since(NOW, "week"), "2026-12-13T22:50:00Z");
    assert.equal(since(NOW, "month"), "2026-11-20T22:50:00Z");
    assert.equal(since(NOW + 28_000, "day"), since(NOW, "day"), "the same minute asks the same");
  });

  it("goes on from a cursor", () => {
    assert.equal(params(recentPath(DEFAULTS, NOW, "1797631883794.us7000u76d")).cursor, "1797631883794.us7000u76d");
  });

  it("sends only plain JSON numbers (ADR 0008)", () => {
    const number = /^-?(0|[1-9][0-9]*)(\.[0-9]+)?$/;
    for (const r of REGIONS) {
      const p = params(recentPath({ ...DEFAULTS, region: r.id }, NOW));
      for (const k of ["min_magnitude", "min_latitude", "max_latitude", "min_longitude", "max_longitude", "limit"]) {
        if (p[k] !== undefined) assert.match(p[k], number, `${r.id} ${k}`);
      }
    }
  });
});

describe("the screen's address", () => {
  it("leaves the defaults out, and reads back what it wrote", () => {
    assert.equal(filtersHref(DEFAULTS), "/quakes");
    const f = { region: "japan", magnitude: "2.5", period: "week" };
    const href = filtersHref(f);
    assert.equal(href, "/quakes?region=japan&min_magnitude=2.5&period=week");
    assert.deepEqual(readFilters(params(href)), { filters: f, unknown: [] });
  });

  it("falls back to the default for a value it doesn't offer, and says which", () => {
    assert.deepEqual(readFilters({ region: "atlantis", min_magnitude: "9.9", period: "week" }), {
      filters: { region: "", magnitude: "4.5", period: "week" },
      unknown: ["region", "min_magnitude"],
    });
    assert.deepEqual(readFilters({ region: "" }), { filters: DEFAULTS, unknown: [] });
  });
});

describe("a quake on the map and in the list", () => {
  it("places the Pacific in the middle, 30°W at the edges", () => {
    assert.deepEqual(xy(150, 0), [720, 360]);
    assert.deepEqual(xy(-30, 80), [0, 40]);
    assert.deepEqual(xy(-30.25, -60), [1439, 600]);
    assert.deepEqual(xy(180, 0), [840, 360]);
    assert.deepEqual(xy(-180, 0), [840, 360]);
  });

  it("draws a box as one rectangle, or two where it crosses 30°W", () => {
    assert.deepEqual(boxRects([50, 72, 165, -129]), [[780, 72, 264, 88]]);
    assert.deepEqual(boxRects([0, 10, -40, 10]), [[1400, 320, 40, 40], [0, 320, 160, 40]]);
  });

  it("sizes by magnitude, and says none when there's none", () => {
    assert.equal(radius(undefined), 4);
    assert.equal(radius(2.5), 5);
    assert.equal(radius(7.1), 18.8);
    assert.deepEqual([4.4, 4.5, 5.9, 6, undefined].map(magnitudeSize), ["s", "m", "m", "l", "none"]);
  });

  it("says depth and how long ago", () => {
    assert.equal(depthText(86.06), "86.1 km deep");
    assert.equal(depthText(-1.2), "1.2 km above sea level");
    const at = "2026-12-20T22:00:00Z";
    const ago = (minutes: number) => agoText(at, Date.parse(at) + minutes * 60_000);
    assert.deepEqual([ago(0.5), ago(38), ago(5 * 60 + 3), ago(26 * 60), ago(3 * 24 * 60)], ["now", "38 min. ago", "5 hr. ago", "yesterday", "3 days ago"]);
  });
});
