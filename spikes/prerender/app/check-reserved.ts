// Fails the build if a top-level path the app or the gateway uses isn't in
// the pages contract's reserved slugs, so a new route can't ship while a page
// could still take its address.
import { readFileSync } from "node:fs";
import { APP_ROUTES, GATEWAY_PATHS, SERVER_PATHS } from "./src/routes.ts";

const contract = JSON.parse(readFileSync(process.argv[2] ?? "contract.json", "utf8"));
const reserved = new Set<string>(contract.$defs.Slug.not.enum);
const missing = [...APP_ROUTES, ...GATEWAY_PATHS, ...SERVER_PATHS].filter((p) => !reserved.has(p));
if (missing.length) {
  console.error(`check-reserved: not reserved in the pages contract: ${missing.join(", ")}`);
  process.exit(1);
}
console.log(`check-reserved: ${reserved.size} reserved slugs cover the app's routes and the gateway's paths`);
