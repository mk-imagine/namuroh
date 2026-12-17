// The database tests: run by test-db.sh against Oracle Free with the
// repository's migrations and the local fixtures applied. They sign in as
// svc_pages_app, as the service does, and as the admin user only to count
// sessions and to write rows the runtime user may not (ADR 0010, #193).
import assert from "node:assert/strict";
import { randomBytes } from "node:crypto";
import { afterEach, describe, it } from "node:test";
import { setTimeout as sleep } from "node:timers/promises";
import oracledb from "oracledb";
import { type DbConfig, dbConfigFromEnv, OracleStore, openPool, Unavailable } from "../src/db.ts";

const ENV = process.env;
const pools: oracledb.Pool[] = [];

function config(changes: Partial<DbConfig> = {}): DbConfig {
  return { ...dbConfigFromEnv(ENV), poolTimeout: 2, queueTimeout: 1_000, retryFor: 1_000, ...changes };
}

async function pool(cfg: DbConfig): Promise<oracledb.Pool> {
  const p = await openPool(cfg);
  pools.push(p);
  return p;
}

async function admin<T>(f: (c: oracledb.Connection) => Promise<T>): Promise<T> {
  const c = await oracledb.getConnection({ user: ENV.ADMIN_USER, password: ENV.ADMIN_PASSWORD, connectString: ENV.DB_DSN });
  try {
    return await f(c);
  } finally {
    await c.close();
  }
}

// The runtime user's sessions, as the database counts them.
async function sessions(): Promise<number> {
  return admin(async (c) => {
    const r = await c.execute<[number]>("select count(*) from v$session where username = upper(:u)", { u: ENV.DB_USER });
    return r.rows![0]![0];
  });
}

// Waits until the count settles at `want`, up to `ms`.
async function sessionsReach(want: number, ms: number): Promise<number> {
  const deadline = Date.now() + ms;
  let n = await sessions();
  while (n !== want && Date.now() < deadline) {
    await sleep(250);
    n = await sessions();
  }
  return n;
}

// Each test's pools close at its end, so no test sees another's sessions.
afterEach(async () => {
  for (const p of pools.splice(0)) await p.close(0).catch(() => {});
  await sessionsReach(0, 10_000);
});

describe("the pages", () => {
  it("reads the page the migrations seed, once the local fixtures publish it, its Markdown whole", async () => {
    const store = new OracleStore(await pool(config()), config());
    const p = await store.published("about");
    assert.ok(p);
    assert.equal(p.slug, "about");
    assert.equal(p.title, "About");
    assert.ok(p.description.length > 0);
    assert.match(p.markdown, /^This site is being built\./);
    assert.match(p.markdown, /^# What is here$/m);
    assert.match(p.updated_at, /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$/);
    assert.equal(await store.published("no-such-page"), null);
  });

  it("never serves a draft, but lists it; a long multibyte page comes back whole", async () => {
    const slug = `test-${randomBytes(4).toString("hex")}`;
    const long = "한국어 텍스트 ".repeat(5000); // over 32 KB in UTF-8: a CLOB past any varchar2
    await admin(async (c) => {
      await c.execute(
        "insert into svc_pages.pages (slug, title, description, markdown, published) values (:s, 'Draft', 'd', :m, false)",
        { s: slug, m: { val: long, type: oracledb.CLOB } },
        { autoCommit: true },
      );
    });
    try {
      const store = new OracleStore(await pool(config()), config());
      assert.equal(await store.published(slug), null, "a draft was served");
      const listed = (await store.list()).find((p) => p.slug === slug);
      assert.deepEqual(listed && { slug: listed.slug, published: listed.published }, { slug, published: false });
      await admin((c) => c.execute("update svc_pages.pages set published = true where slug = :s", { s: slug }, { autoCommit: true }));
      assert.equal((await store.published(slug))?.markdown, long);
    } finally {
      await admin((c) => c.execute("delete from svc_pages.pages where slug = :s", { s: slug }, { autoCommit: true }));
    }
  });

  it("refuses, in the database, a slug that isn't an address", async () => {
    await admin(async (c) => {
      await assert.rejects(
        c.execute("insert into svc_pages.pages (slug, title, description, markdown) values ('Not_A-slug', 't', 'd', 'm')"),
        /ORA-02290/,
      );
    });
  });

  it("gives the runtime user reads only", async () => {
    const c = await oracledb.getConnection({ user: ENV.DB_USER, password: dbConfigFromEnv(ENV).password, connectString: ENV.DB_DSN });
    try {
      await assert.rejects(c.execute("update svc_pages.pages set title = 'x' where slug = 'about'"), /ORA-01031|ORA-41900/);
      await assert.rejects(c.execute("delete from svc_pages.pages"), /ORA-01031|ORA-41900/);
      await assert.rejects(c.execute("create table svc_pages.x (a number)"), /ORA-01031|ORA-41900/);
    } finally {
      await c.close();
    }
  });
});

describe("the pool (ADR 0010)", () => {
  it("holds no session before a request, at most its cap of 2 under load, and none once idle", async () => {
    assert.equal(await sessionsReach(0, 15_000), 0, "sessions left from earlier tests");
    const cfg = config();
    const p = await pool(cfg);
    assert.equal(await sessions(), 0, "the pool opened a session at start");
    const store = new OracleStore(p, cfg);
    // Two held: the cap. Two more requests queue on the pool, and get
    // through as each is freed.
    const held = [await p.getConnection(), await p.getConnection()];
    assert.equal(await sessions(), 2);
    const queued = [store.published("about"), store.published("about")];
    await sleep(300);
    assert.equal(await sessions(), 2, "the pool went past its cap");
    await held[0]!.close();
    await held[1]!.close();
    for (const q of queued) assert.equal((await q)?.slug, "about");
    // Idle: closed 1 to 2 times poolTimeout (2 s here) after the last use.
    assert.equal(await sessionsReach(0, 10_000), 0, "idle sessions stayed open");
  });

  it("answers Unavailable (503) when the pool stays full past queueTimeout", async () => {
    const cfg = config({ queueTimeout: 500 });
    const p = await pool(cfg);
    const held = [await p.getConnection(), await p.getConnection()];
    try {
      const start = Date.now();
      await assert.rejects(new OracleStore(p, cfg).published("about"), Unavailable);
      const waited = Date.now() - start;
      assert.ok(waited >= 450 && waited < 3_000, `waited ${waited} ms`);
    } finally {
      for (const h of held) await h.close();
    }
  });

  it("is refused by the database past the profile's cap (ORA-02391), retried, then Unavailable", async () => {
    // A pool set over the runtime user's SESSIONS_PER_USER (2): the profile,
    // not the pool, stops the third session.
    const cfg = config({ poolMax: 3, retryFor: 800 });
    const p = await pool(cfg);
    const held = [await p.getConnection(), await p.getConnection()];
    try {
      await assert.rejects(p.getConnection(), /ORA-02391/);
      await assert.rejects(new OracleStore(p, cfg).published("about"), Unavailable);
      assert.equal(await sessions(), 2);
      // A session freed during the retries lets the request through.
      const late = new OracleStore(p, { ...cfg, retryFor: 3_000 }).published("about");
      await sleep(300);
      await held.pop()!.close();
      assert.equal((await late)?.slug, "about");
    } finally {
      for (const h of held) await h.close();
    }
  });

  it("doesn't retry a wrong password", async () => {
    const cfg = config({ password: "wrong-password", retryFor: 5_000 });
    const start = Date.now();
    await assert.rejects(new OracleStore(await pool(cfg), cfg).published("about"), Unavailable);
    assert.ok(Date.now() - start < 4_000, "a wrong password was retried");
  });
});
