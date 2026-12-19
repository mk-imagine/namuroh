// Ajv's start cost in a cold Node process: importing it, then compiling the
// pages contract's shapes, as the pages service does at start.
const t = performance.now();
const { Ajv2020 } = await import("ajv/dist/2020.js");
const addFormats = (await import("ajv-formats")).default;
const { readFileSync } = await import("node:fs");
const t1 = performance.now();
const a = new Ajv2020({ strict: true });
addFormats.default(a, ["uuid", "date-time", "date", "uri", "email"]);
a.addSchema(JSON.parse(readFileSync("schemas/pages.json", "utf8")), "p");
for (const n of ["Page", "PageInput", "PageList", "PageRecord", "PublishedList", "Slug", "Rendered", "Error"]) a.getSchema(`p#/$defs/${n}`);
console.log(`import ${(t1 - t).toFixed(1)} ms, compile the pages contract ${(performance.now() - t1).toFixed(1)} ms`);
