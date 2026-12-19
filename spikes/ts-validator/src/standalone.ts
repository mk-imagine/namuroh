// Ajv's standalone code: the same validators, compiled at build time into a
// module, so the browser runs no code generation (no new Function, which the
// app's CSP of default-src 'self' forbids).
import { readFileSync, writeFileSync } from "node:fs";
import { Ajv2020 } from "ajv/dist/2020.js";
import addFormats from "ajv-formats";
import standaloneCode from "ajv/dist/standalone/index.js";
const ajv = new Ajv2020({ strict: true, code: { source: true, esm: true } });
addFormats.default(ajv, ["date-time"]);
ajv.addSchema(JSON.parse(readFileSync("schemas/pages.json", "utf8")), "pages.json");
const code = standaloneCode.default(ajv, {
  isPage: "pages.json#/$defs/Page",
  isPageList: "pages.json#/$defs/PageList",
  isPageRecord: "pages.json#/$defs/PageRecord",
});
writeFileSync("out/standalone-validators.js", code);
console.log("standalone module:", code.length, "bytes; imports:", [...new Set(code.match(/require\("[^"]+"\)/g) ?? [])].join(", "));
