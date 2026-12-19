// The check before a public file is written (ADR 0008, rule 3; #48): the
// pages service's answer for a page, against the pages contract's own Page,
// with Ajv, compiled once at start. The file is public and named for the
// slug asked, so the answer must be a page and must be that slug's.
import { Ajv2020, type ValidateFunction } from "ajv/dist/2020.js";
import addFormats from "ajv-formats";
import type { Page } from "../src/contract/pages.ts";

export type PageCheck = (p: unknown, slug: string) => { ok: true; page: Page } | { ok: false; error: string };

// The pages service's settings (services/pages/src/platform/http.ts): strict,
// no coercion, no defaults, no removing fields.
export function pageCheck(contract: unknown): PageCheck {
  const ajv = new Ajv2020({ strict: true, allErrors: false, coerceTypes: false, useDefaults: false });
  // ajv-formats is CommonJS: under Node's ESM its plugin is the import's .default.
  addFormats.default(ajv, ["uuid", "date-time", "date", "uri", "email"]);
  ajv.addSchema(contract as object, "contract.json");
  const found = ajv.getSchema<Page>("contract.json#/$defs/Page");
  if (!found) throw new Error("the pages contract has no $defs/Page");
  const isPage = found as ValidateFunction<Page>; // the contract's schemas are synchronous
  return (p, slug) => {
    if (!isPage(p)) {
      const e = isPage.errors?.[0];
      return { ok: false, error: e ? `${e.instancePath || "the answer"} ${e.message}` : "not a page" };
    }
    if (p.slug !== slug) return { ok: false, error: `the answer is ${p.slug}'s, not ${slug}'s` };
    return { ok: true, page: p };
  };
}
