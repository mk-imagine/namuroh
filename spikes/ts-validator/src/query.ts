// Issue #48's spike: a query string at a TypeScript trust boundary.
// URLSearchParams gives strings, so a schema's `type: number` can't be
// checked on them as they come. Three readers, each then checked by Ajv
// against the quakes contract's QuakeQuery:
//   raw      the strings as they come, into Ajv (no conversion)
//   coerce   Ajv's own coerceTypes: true
//   number   Number(s), the obvious hand conversion
//   strict   a JSON-number grammar, as Rust reads each parameter as its type
import { readFileSync } from "node:fs";
import { Ajv2020 } from "ajv/dist/2020.js";

const schema = JSON.parse(readFileSync("schemas/quakes.json", "utf8"));
const strictAjv = new Ajv2020({ strict: true, coerceTypes: false });
strictAjv.addSchema(schema, "q.json");
const check = strictAjv.getSchema("q.json#/$defs/QuakeQuery")!;
const coerceAjv = new Ajv2020({ strict: true, coerceTypes: true });
coerceAjv.addSchema(schema, "q.json");
const checkCoerce = coerceAjv.getSchema("q.json#/$defs/QuakeQuery")!;
const props = schema.$defs.QuakeQuery.properties as Record<string, { type: string }>;

const NUMBER = /^-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?$/;
type Reader = (q: URLSearchParams) => Record<string, unknown> | "refused";
const readers: Record<string, Reader> = {
  raw: (q) => Object.fromEntries([...q].filter(([k]) => k in props)),
  coerce: (q) => Object.fromEntries([...q].filter(([k]) => k in props)),
  number: (q) => Object.fromEntries([...q].filter(([k]) => k in props).map(([k, s]) => [k, Number(s)])),
  strict: (q) => {
    const out: Record<string, unknown> = {};
    for (const k of Object.keys(props)) {
      const all = q.getAll(k);
      if (all.length === 0) continue;
      if (all.length > 1) return "refused";
      if (!NUMBER.test(all[0]!)) return "refused";
      const n = Number(all[0]);
      if (!Number.isFinite(n)) return "refused";
      out[k] = n;
    }
    return out;
  },
};

// Each: the query, and whether the contract allows it.
const cases: [string, boolean][] = [
  ["limit=100", true],
  ["min_magnitude=2.5", true],
  ["min_latitude=-90&max_latitude=90", true],
  ["limit=1e2", true], // a JSON number, = 100
  ["limit=501", false],
  ["limit=0", false],
  ["limit=1.5", false],
  ["min_latitude=90.00000000000001", false],
  ["limit=", false],
  ["limit=%20", false],
  ["limit=0x10", false],
  ["limit=+5", false],
  ["limit=5abc", false],
  ["min_magnitude=Infinity", false],
  ["min_magnitude=NaN", false],
  ["limit=600&limit=1", false], // given twice, the last valid
  ["min_latitude=1,2", false],
  ["unknown=1", true], // ignored, as unknown fields are
];

const result: Record<string, { right: number; wrong: string[] }> = {};
for (const name of Object.keys(readers)) result[name] = { right: 0, wrong: [] };
for (const [qs, allowed] of cases) {
  const q = new URLSearchParams(qs);
  const line: Record<string, string> = { query: qs, contract: allowed ? "accept" : "refuse" };
  for (const [name, read] of Object.entries(readers)) {
    const o = read(q);
    let ok: boolean;
    if (o === "refused") ok = false;
    else if (name === "coerce") ok = checkCoerce(o) as boolean;
    else ok = check(o) as boolean;
    line[name] = ok ? `accepted ${JSON.stringify(o)}` : "refused";
    if (ok === allowed) result[name]!.right++;
    else result[name]!.wrong.push(qs);
  }
  console.log(JSON.stringify(line));
}
console.log("\nSUMMARY of", cases.length, "queries");
for (const [name, r] of Object.entries(result)) console.log(name.padEnd(7), "right", r.right, "wrong", r.wrong.length, JSON.stringify(r.wrong));
