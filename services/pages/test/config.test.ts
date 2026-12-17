// The pool's settings (ADR 0010) and the database configuration.
import assert from "node:assert/strict";
import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, it } from "node:test";
import { dbConfigFromEnv, poolAttributes } from "../src/db.ts";

const ENV = { DB_DSN: "(description=...)", DB_USER: "svc_pages_app", DB_PASSWORD: "pw", DB_SCHEMA: "svc_pages" };

describe("the database configuration", () => {
  it("follows ADR 0010's TypeScript row: 0 to the cap of 2, 60 s idle, 5 s queue", () => {
    const a = poolAttributes(dbConfigFromEnv(ENV));
    assert.equal(a.poolMin, 0);
    assert.equal(a.poolMax, 2);
    assert.equal(a.poolIncrement, 1);
    assert.equal(a.poolTimeout, 60);
    assert.equal(a.queueTimeout, 5000);
  });

  it("takes the password from a file, as production hands it over", () => {
    const f = join(mkdtempSync(join(tmpdir(), "pages-")), "pw");
    writeFileSync(f, "from-file\n");
    const { DB_PASSWORD: _, ...rest } = ENV;
    assert.equal(dbConfigFromEnv({ ...rest, DB_PASSWORD_FILE: f }).password, "from-file");
    assert.throws(() => dbConfigFromEnv({ ...ENV, DB_PASSWORD_FILE: f }), /both/);
    writeFileSync(f, "\n");
    assert.throws(() => dbConfigFromEnv({ ...rest, DB_PASSWORD_FILE: f }), /empty/);
  });

  it("refuses what's missing, a schema name that isn't one, and a pool outside 1 to 22", () => {
    for (const k of Object.keys(ENV)) {
      const env: Record<string, string> = { ...ENV };
      delete env[k];
      assert.throws(() => dbConfigFromEnv(env), Error, k);
    }
    assert.throws(() => dbConfigFromEnv({ ...ENV, DB_SCHEMA: "svc_pages; drop table x" }));
    for (const v of ["0", "23", "1.5", "two"]) assert.throws(() => dbConfigFromEnv({ ...ENV, DB_POOL_MAX: v }), Error, v);
    assert.equal(dbConfigFromEnv({ ...ENV, DB_POOL_MAX: "3" }).poolMax, 3);
  });
});
