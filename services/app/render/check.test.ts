// The renderer's check before a public file is written (render/check.ts),
// against the pages contract the build generated its types from
// (CONTRACT, /contracts/pages.json in the test stage).
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { describe, it } from "node:test";
import { pageCheck } from "./check.ts";

const check = pageCheck(JSON.parse(readFileSync(process.env.CONTRACT ?? "/contracts/pages.json", "utf8")));
const PAGE = { slug: "about", title: "About", description: "Who.", markdown: "# Hi", updated_at: "2026-12-19T00:00:00.000000Z" };

describe("the check before a page's file is written", () => {
  it("accepts a page the contract accepts, fields it doesn't know included", () => {
    assert.deepEqual(check(PAGE, "about"), { ok: true, page: PAGE });
    assert.equal(check({ ...PAGE, a_field_from_the_future: 1 }, "about").ok, true);
  });

  // The hand-written check it replaces let the first five through.
  const bad: [string, unknown][] = [
    ["an empty title", { ...PAGE, title: "" }],
    ["an empty Markdown", { ...PAGE, markdown: "" }],
    ["a description over 300", { ...PAGE, description: "d".repeat(301) }],
    ["a title over 200", { ...PAGE, title: "t".repeat(201) }],
    ["updated_at not a date-time", { ...PAGE, updated_at: "yesterday" }],
    ["a title that's a number", { ...PAGE, title: 5 }],
    ["no markdown", { slug: "about", title: "About", description: "Who.", updated_at: PAGE.updated_at }],
    ["a reserved slug", { ...PAGE, slug: "admin" }],
    ["null", null],
    ["an array", [PAGE]],
  ];
  for (const [name, p] of bad) {
    it(`refuses ${name}`, () => {
      const r = check(p, (p as { slug?: string } | null)?.slug ?? "about");
      assert.equal(r.ok, false);
      assert.equal(typeof (r as { error: string }).error, "string");
    });
  }

  it("refuses another slug's page", () => {
    assert.deepEqual(check({ ...PAGE, slug: "cv" }, "about"), { ok: false, error: "the answer is cv's, not about's" });
  });
});
