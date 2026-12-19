// The contracts check's TypeScript reader (ADR 0008, rule 3): each
// contracts/<service>/contract.json compiled whole by Ajv as the TypeScript
// services load it (Ajv2020, strict, the formats they register), so a schema
// that Python's or Rust's validator accepts but Ajv refuses fails here, not
// at a TypeScript service's start. Every shape under $defs is compiled.
import { readdirSync, readFileSync, existsSync } from "node:fs";
import { Ajv2020 } from "ajv/dist/2020.js";
import addFormats from "ajv-formats";

const root = process.argv[2] ?? "/contracts";
let failed = 0;
for (const service of readdirSync(root).sort()) {
  const path = `${root}/${service}/contract.json`;
  if (!existsSync(path)) continue;
  // The pages service's settings (services/pages/src/platform/http.ts).
  const ajv = new Ajv2020({ strict: true, allErrors: false, coerceTypes: false, useDefaults: false });
  addFormats.default(ajv, ["uuid", "date-time", "date", "uri", "email"]);
  try {
    const schema = JSON.parse(readFileSync(path, "utf8"));
    ajv.addSchema(schema, "contract.json");
    for (const name of Object.keys(schema.$defs ?? {})) ajv.getSchema(`contract.json#/$defs/${name}`);
    console.log(`ok      ${service}: contract.json compiles under Ajv's strict mode`);
  } catch (e) {
    console.log(`STRICT  ${service}: contract.json: ${e.message.split("\n")[0]}`);
    failed = 1;
  }
}
process.exit(failed);
