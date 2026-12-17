// Run in the build (ADR 0019): fails unless the pages contract reserves every
// top-level path the app, the gateway or the app's server uses, so a new
// route can't ship while a page could take its address; and unless the app's
// slug pattern is the contract's.
//   node check-reserved.ts <contracts/pages/contract.json>
import { readFileSync } from "node:fs";
import { APP_ROUTES, GATEWAY_PATHS, SERVER_PATHS, SLUG } from "./src/routes.ts";

const slug = JSON.parse(readFileSync(process.argv[2] ?? "contract.json", "utf8")).$defs.Slug;
const reserved = new Set<string>(slug.not.enum);
const missing = [...APP_ROUTES, ...GATEWAY_PATHS, ...SERVER_PATHS].filter((p) => !reserved.has(p));
if (missing.length) {
  console.error(`check-reserved: not reserved in the pages contract: ${missing.join(", ")}`);
  process.exit(1);
}
if (slug.pattern !== SLUG) {
  console.error(`check-reserved: src/routes.ts's SLUG ${SLUG} isn't the contract's pattern ${slug.pattern}`);
  process.exit(1);
}
console.log(`check-reserved: ${reserved.size} reserved slugs cover the app's routes, the gateway's paths and the server's own`);
