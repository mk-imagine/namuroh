// Issue #48's spike: hostile inputs at a TypeScript trust boundary.
// For each input: what the generated types alone do (JSON.parse, then a
// cast: whatever parses is "accepted"), what Ajv against the contract does,
// what a hand-written guard does where the repo has one (the renderer's
// isPage), and what the value becomes downstream (JSON.stringify, as the
// service would store or echo it).
import { readFileSync } from "node:fs";
import { Ajv2020, type ValidateFunction } from "ajv/dist/2020.js";
import addFormats from "ajv-formats";
import type { NewPlace, Place } from "../gen/quakes.ts";
import type { Page, PageInput } from "../gen/pages.ts";

const load = (n: string) => JSON.parse(readFileSync(`schemas/${n}.json`, "utf8"));
// The pages service's settings (services/pages/src/platform/http.ts).
const ajv = new Ajv2020({ strict: true, allErrors: false, coerceTypes: false, useDefaults: false });
addFormats.default(ajv, ["uuid", "date-time", "date", "uri", "email"]);
let t0 = performance.now();
ajv.addSchema(load("pages"), "pages.json");
ajv.addSchema(load("quakes"), "quakes.json");
const feedSchema = load("feed");
function feedAjv() {
  const a = new Ajv2020({ strict: true, strictTuples: false, coerceTypes: false, useDefaults: false });
  addFormats.default(a, ["date-time"]);
  return a;
}
const shape = (c: string, n: string): ValidateFunction => ajv.getSchema(`${c}.json#/$defs/${n}`)!;
const v = {
  PageInput: shape("pages", "PageInput"),
  Page: shape("pages", "Page"),
  NewPlace: shape("quakes", "NewPlace"),
  Place: shape("quakes", "Place"),
  // spikes/quakes/feed.schema.json, written for Rust's jsonschema crate,
  // fails Ajv's strict mode as it is (strictTuples: prefixItems without
  // maxItems or items), so the feed gets its own Ajv with that one check off.
  Feed: feedAjv().compile(feedSchema),
};
const compileMs = performance.now() - t0;

// The renderer's hand-written guard, copied from services/app/render/server.ts.
function isPage(p: unknown, slug: string): p is Page {
  const x = p as Record<string, unknown>;
  return (
    typeof x === "object" && x !== null && x.slug === slug &&
    ["title", "description", "markdown", "updated_at"].every((k) => typeof x[k] === "string")
  );
}

type Case = { shape: keyof typeof v; name: string; json: string; valid?: boolean };
const place = (o: Record<string, unknown>) => ({ name: "Home", latitude: 37.7, longitude: -122.4, radius_km: 50, ...o });
const page = (o: Record<string, unknown>) => ({
  slug: "about", title: "About", description: "Who.", markdown: "# Hi", updated_at: "2026-12-19T00:00:00.000000Z", ...o,
});
const input = (o: Record<string, unknown>) => ({ title: "About", description: "Who.", markdown: "# Hi", published: true, ...o });
const J = JSON.stringify;
const sub = (json: string, from: string, to: string) => json.replace(from, to);
const big = "x".repeat(10 * 1024 * 1024);

const cases: Case[] = [
  // NewPlace: a request body with numbers (the quakes contract, Rust's 17).
  { shape: "NewPlace", name: "valid", json: J(place({})), valid: true },
  { shape: "NewPlace", name: "an unknown field (must be accepted)", json: J(place({ a_field_from_the_future: 1 })), valid: true },
  { shape: "NewPlace", name: "latitude 90.00000000000001", json: sub(J(place({ latitude: 0 })), '"latitude":0', '"latitude":90.00000000000001') },
  { shape: "NewPlace", name: "latitude -91", json: J(place({ latitude: -91 })) },
  { shape: "NewPlace", name: "longitude 1000", json: J(place({ longitude: 1000 })) },
  { shape: "NewPlace", name: "radius_km 0.9999999999999999 (under minimum 1)", json: sub(J(place({ radius_km: 0 })), '"radius_km":0', '"radius_km":0.9999999999999999') },
  { shape: "NewPlace", name: "radius_km 2000.0000000000002 (over maximum 2000)", json: sub(J(place({ radius_km: 0 })), '"radius_km":0', '"radius_km":2000.0000000000002') },
  { shape: "NewPlace", name: "radius_km 0", json: J(place({ radius_km: 0 })) },
  { shape: "NewPlace", name: "latitude 1e400 (Infinity after JSON.parse)", json: sub(J(place({ latitude: 0 })), '"latitude":0', '"latitude":1e400') },
  { shape: "NewPlace", name: "radius_km -1e400", json: sub(J(place({ radius_km: 0 })), '"radius_km":0', '"radius_km":-1e400') },
  { shape: "NewPlace", name: "latitude as a string", json: J(place({ latitude: "37.7" })) },
  { shape: "NewPlace", name: "latitude null", json: J(place({ latitude: null })) },
  { shape: "NewPlace", name: "latitude true", json: J(place({ latitude: true })) },
  { shape: "NewPlace", name: "radius_km missing", json: J({ name: "Home", latitude: 1, longitude: 1 }) },
  { shape: "NewPlace", name: "name empty", json: J(place({ name: "" })) },
  { shape: "NewPlace", name: "name 101 characters", json: J(place({ name: "n".repeat(101) })) },
  { shape: "NewPlace", name: "name 10 MiB", json: J(place({ name: big })) },
  { shape: "NewPlace", name: "name a number", json: J(place({ name: 5 })) },
  { shape: "NewPlace", name: "name an object", json: J(place({ name: { toString: "x" } })) },
  { shape: "NewPlace", name: "name a lone surrogate (\\ud800)", json: sub(J(place({ name: "X" })), '"X"', '"\\ud800"'), valid: true },
  { shape: "NewPlace", name: "__proto__ as a field", json: sub(J(place({ zz: 1 })), '"zz":1', '"__proto__":{"admin":true}'), valid: true },
  { shape: "NewPlace", name: "the body null", json: "null" },
  { shape: "NewPlace", name: "the body an array", json: "[]" },
  { shape: "NewPlace", name: "the body a string", json: '"x"' },
  { shape: "NewPlace", name: "the body a number", json: "5" },
  { shape: "NewPlace", name: "a duplicate key, the last valid", json: sub(J(place({ latitude: 1 })), '"latitude":1', '"latitude":200,"latitude":1'), valid: true },
  { shape: "NewPlace", name: "a duplicate key, the last invalid", json: sub(J(place({ latitude: 1 })), '"latitude":1', '"latitude":1,"latitude":200') },
  // PageInput: the pages service's own body (strings only).
  { shape: "PageInput", name: "valid", json: J(input({})), valid: true },
  { shape: "PageInput", name: "title empty", json: J(input({ title: "" })) },
  { shape: "PageInput", name: "title 201 characters", json: J(input({ title: "t".repeat(201) })) },
  { shape: "PageInput", name: "description 301 characters", json: J(input({ description: "d".repeat(301) })) },
  { shape: "PageInput", name: "markdown 200,001 characters", json: J(input({ markdown: "m".repeat(200_001) })) },
  { shape: "PageInput", name: "markdown 200,000 astral characters (400,000 UTF-16 units)", json: J(input({ markdown: "😀".repeat(200_000) })), valid: true },
  { shape: "PageInput", name: "published as a string", json: J(input({ published: "true" })) },
  { shape: "PageInput", name: "published missing", json: J({ title: "a", description: "b", markdown: "c" }) },
  { shape: "PageInput", name: "title a number", json: J(input({ title: 5 })) },
  // Page: a response from another service, as the renderer reads it.
  { shape: "Page", name: "valid", json: J(page({})), valid: true },
  { shape: "Page", name: "title empty", json: J(page({ title: "" })) },
  { shape: "Page", name: "description 301 characters", json: J(page({ description: "d".repeat(301) })) },
  { shape: "Page", name: "markdown empty", json: J(page({ markdown: "" })) },
  { shape: "Page", name: "updated_at not a date-time", json: J(page({ updated_at: "yesterday" })) },
  { shape: "Page", name: "title 201 characters", json: J(page({ title: "t".repeat(201) })) },
  { shape: "Page", name: "title a number", json: J(page({ title: 5 })) },
  // Place: a response with an integer ID.
  { shape: "Place", name: "id 9007199254740993 (2^53 + 1)", json: sub(J({ id: 0, name: "a", latitude: 1, longitude: 1, radius_km: 1, created_at: "2026-12-19T00:00:00Z" }), '"id":0', '"id":9007199254740993'), valid: true },
  { shape: "Place", name: "id 1.5", json: J({ id: 1.5, name: "a", latitude: 1, longitude: 1, radius_km: 1, created_at: "2026-12-19T00:00:00Z" }) },
];

// Upstream data: USGS's feed, as ADR 0021 checks it.
const feature = (o: Record<string, unknown> = {}, coords: unknown = [-122.4, 37.7, 8.1]) => ({
  type: "Feature", id: "nc75095651",
  properties: { mag: 2.6, magType: "md", place: "somewhere", time: 1734567890123, updated: 1734567890123, url: "https://earthquake.usgs.gov/x", ...o },
  geometry: { type: "Point", coordinates: coords },
});
const feed = (f: unknown[], meta: Record<string, unknown> = {}) => ({ type: "FeatureCollection", metadata: { generated: 1734567890123, count: f.length, ...meta }, features: f });
cases.push(
  { shape: "Feed", name: "valid", json: J(feed([feature()])), valid: true },
  { shape: "Feed", name: "latitude 200", json: J(feed([feature({}, [-122.4, 200, 8.1])])) },
  { shape: "Feed", name: "depth 1e400 (only type: number)", json: sub(J(feed([feature({}, [-122.4, 37.7, 7777])])), "7777", "1e400") },
  { shape: "Feed", name: "mag \"2.6\" as a string", json: J(feed([feature({ mag: "2.6" })])) },
  { shape: "Feed", name: "time missing", json: J(feed([feature({ time: undefined })])) },
  { shape: "Feed", name: "time 1.5 (not an integer)", json: J(feed([feature({ time: 1.5 })])) },
  { shape: "Feed", name: "generated 9007199254740993", json: sub(J(feed([feature()], { generated: 1 })), '"generated":1', '"generated":9007199254740993'), valid: true },
  { shape: "Feed", name: "url javascript:", json: J(feed([feature({ url: "javascript:alert(1)" })])) },
  { shape: "Feed", name: "features renamed", json: J({ type: "FeatureCollection", metadata: { generated: 1, count: 0 }, quakes: [] }) },
  { shape: "Feed", name: "a maintenance page's JSON", json: J({ error: "maintenance" }) },
);

type Row = { shape: string; name: string; expected: string; typesOnly: string; ajv: string; isPage?: string; downstream: string; ajvUs: number };
const rows: Row[] = [];
for (const c of cases) {
  let parsed: unknown;
  let parseOk = true;
  try {
    parsed = JSON.parse(c.json);
  } catch {
    parseOk = false;
  }
  // The generated types alone: a cast. Typed so tsc checks the cast compiles.
  const typesOnly = parseOk ? "accepted" : "refused (not JSON)";
  if (c.shape === "NewPlace" && parseOk) void (parsed as NewPlace);
  if (c.shape === "PageInput" && parseOk) void (parsed as PageInput);
  if (c.shape === "Place" && parseOk) void (parsed as Place);
  const t = performance.now();
  const ok = parseOk && parsed !== null && v[c.shape](parsed);
  const ajvUs = (performance.now() - t) * 1000;
  const e = v[c.shape].errors?.[0];
  let downstream = "";
  if (parseOk) {
    const s = JSON.stringify(parsed);
    downstream = s.length > 160 ? `${s.length} chars` : s;
  }
  rows.push({
    shape: c.shape,
    name: c.name,
    expected: c.valid ? "accept" : "refuse",
    typesOnly,
    ajv: ok ? "accepted" : `refused: ${e ? `${e.instancePath || "/"} ${e.message}` : parsed === null ? "null" : "?"}`,
    isPage: c.shape === "Page" ? (parseOk && isPage(parsed, "about") ? "accepted" : "refused") : undefined,
    downstream,
    ajvUs: Math.round(ajvUs),
  });
}

for (const r of rows) console.log(JSON.stringify(r));

const wrong = (got: string, exp: string) => (exp === "accept") !== got.startsWith("accepted");
const tally = (k: "typesOnly" | "ajv" | "isPage", only?: string) => {
  const rs = rows.filter((r) => (!only || r.shape === only) && r[k] !== undefined);
  return { cases: rs.length, wrong: rs.filter((r) => wrong(r[k]!, r.expected)).length };
};
console.log("\nSUMMARY (wrong = accepted when the contract refuses, or refused when it accepts)");
for (const s of ["NewPlace", "PageInput", "Page", "Place", "Feed", undefined]) {
  console.log(s ?? "ALL", "types only:", J(tally("typesOnly", s)), "ajv:", J(tally("ajv", s)), s === "Page" ? `isPage: ${J(tally("isPage", s))}` : "");
}
console.log(`Ajv compile, pages + quakes contracts + feed schema, cold: ${compileMs.toFixed(1)} ms`);
// What a value with Infinity becomes when stored or echoed: JSON has no Infinity.
console.log("JSON.stringify({latitude: Infinity}) =", JSON.stringify({ latitude: Infinity }));
console.log("JSON.parse('0.9999999999999999') < 1:", JSON.parse("0.9999999999999999") < 1, "; 2000.0000000000002 > 2000:", JSON.parse("2000.0000000000002") > 2000);
console.log("JSON.parse('9007199254740993') =", JSON.parse("9007199254740993"));

// Validation time for the largest valid page body.
const largest = input({ markdown: "m".repeat(200_000), title: "t".repeat(200), description: "d".repeat(300) });
const N = 2000;
t0 = performance.now();
for (let i = 0; i < N; i++) v.PageInput(largest);
console.log(`PageInput at its largest (200,000 characters): ${(((performance.now() - t0) / N) * 1000).toFixed(1)} us per check`);
const placeBody = place({});
t0 = performance.now();
for (let i = 0; i < 100_000; i++) v.NewPlace(placeBody);
console.log(`NewPlace: ${(((performance.now() - t0) / 100_000) * 1000).toFixed(2)} us per check`);
