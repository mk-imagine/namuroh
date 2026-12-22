// The database tests: run by test-db.sh against Oracle Free with the
// repository's migrations and the local fixtures applied. They sign in as
// svc_pages_app, as the service does, and as the admin user only to count
// sessions and to write rows the runtime user may not (ADR 0010, #193).
import assert from "node:assert/strict";
import { randomBytes } from "node:crypto";
import { afterEach, describe, it } from "node:test";
import { setTimeout as sleep } from "node:timers/promises";
import oracledb from "oracledb";
import { type DbConfig, dbConfigFromEnv, MAX_PAGES, OracleStore, openPool, Unavailable } from "../src/db.ts";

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

  it("lists published pages alone, by slug, 200 at a time, each once, for the renderer's rebuild", async () => {
    const run = randomBytes(4).toString("hex");
    const slugs = Array.from({ length: MAX_PAGES + 3 }, (_, i) => `list-${run}-${String(i).padStart(3, "0")}`);
    const draft = `list-${run}-draft`;
    await admin(async (c) => {
      await c.executeMany(
        "insert into svc_pages.pages (slug, title, description, markdown, published) values (:s, 't', 'd', 'm', true)",
        slugs.map((s) => ({ s })),
        { autoCommit: true },
      );
      await c.execute("insert into svc_pages.pages (slug, title, description, markdown) values (:s, 't', 'd', 'm')", { s: draft }, { autoCommit: true });
    });
    try {
      const store = new OracleStore(await pool(config()), config());
      const seen: string[] = [];
      let after: string | null = null;
      for (let rounds = 0; rounds < 10; rounds++) {
        const r = await store.publishedList(after);
        assert.ok(r.pages.length <= MAX_PAGES);
        for (const p of r.pages) assert.match(p.updated_at, /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$/);
        seen.push(...r.pages.map((p) => p.slug));
        if (r.next === undefined) break;
        assert.equal(r.next, r.pages[r.pages.length - 1]!.slug);
        after = r.next;
      }
      assert.equal(after !== null, true, "more than 200 published pages fit one answer");
      assert.deepEqual([...seen].sort(), seen, "not by slug");
      assert.equal(new Set(seen).size, seen.length, "a page listed twice");
      for (const s of [...slugs, "about"]) assert.ok(seen.includes(s), s);
      assert.ok(!seen.includes(draft), "a draft was listed");
    } finally {
      await admin((c) => c.execute("delete from svc_pages.pages where slug like :p", { p: `list-${run}-%` }, { autoCommit: true }));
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

  it("lets the runtime user read and write pages, and nothing else: not the migration history, not another schema, no DDL", async () => {
    const c = await oracledb.getConnection({ user: ENV.DB_USER, password: dbConfigFromEnv(ENV).password, connectString: ENV.DB_DSN });
    try {
      // Its own table: select (005); insert, update, delete (004).
      assert.ok((await c.execute<[number]>("select count(*) from svc_pages.pages")).rows![0]![0] >= 1);
      await c.execute("insert into svc_pages.pages (slug, title, description, markdown) values ('grant-check', 't', 'd', 'm')");
      assert.equal((await c.execute("update svc_pages.pages set title = 'u' where slug = 'grant-check'")).rowsAffected, 1);
      assert.equal((await c.execute("delete from svc_pages.pages where slug = 'grant-check'")).rowsAffected, 1);
      await c.rollback();
      // Its schema's migration history: no grant on it, so neither readable
      // nor writable; Oracle says it doesn't exist. Rolled back, so a grant
      // that lets a write through changes nothing.
      await assert.rejects(c.execute("select count(*) from svc_pages.schema_migrations"), /ORA-00942/);
      await assert.rejects(
        c.execute("insert into svc_pages.schema_migrations (filename, sha256) values ('999_ahead.sql', 'x')"),
        /ORA-00942/,
      );
      await assert.rejects(c.execute("update svc_pages.schema_migrations set sha256 = 'x'"), /ORA-00942/);
      await assert.rejects(c.execute("delete from svc_pages.schema_migrations"), /ORA-00942/);
      await c.rollback();
      await assert.rejects(c.execute("create table svc_pages.x (a number)"), /ORA-01031|ORA-41900/);
      await assert.rejects(c.execute("alter table svc_pages.pages add (x number)"), /ORA-01031|ORA-41900/);
      await assert.rejects(c.execute("drop table svc_pages.pages"), /ORA-01031|ORA-41900/);
      await assert.rejects(c.execute("delete from svc_whoami.notes"), /ORA-00942|ORA-01031|ORA-41900/);
    } finally {
      await c.close();
    }
    // And its grants, as a list: object grants on pages alone (svc_pages/004,
    // 005), and no schema privilege (#224), which would reach the migration
    // history and every later table.
    const granted = await admin(async (c) => {
      const rows = async (sql: string) =>
        ((await c.execute<[string]>(sql, { u: ENV.DB_USER!.toUpperCase() })).rows ?? []).map((r) => r[0]);
      return {
        object: await rows("select owner || '.' || table_name || ' ' || privilege from dba_tab_privs where grantee = :u order by 1"),
        schema: await rows("select privilege || ' on ' || schema from dba_schema_privs where grantee = :u order by 1"),
        system: await rows("select privilege from dba_sys_privs where grantee = :u order by 1"),
      };
    });
    assert.deepEqual(granted, {
      object: ["DELETE", "INSERT", "SELECT", "UPDATE"].map((p) => `SVC_PAGES.PAGES ${p}`),
      schema: [],
      system: ["CREATE SESSION"],
    });
  });
});

const INPUT = { title: "T", description: "D", markdown: "M", published: false };

describe("editing", () => {
  const slug = () => `edit-${randomBytes(4).toString("hex")}`;
  afterEach(async () => {
    await admin((c) => c.execute("delete from svc_pages.pages where slug like 'edit-%'", {}, { autoCommit: true }));
  });

  it("creates a draft, never served, with a version; a second create of the slug is refused", async () => {
    const store = new OracleStore(await pool(config()), config());
    const s = slug();
    const v = await store.create(s, INPUT);
    assert.ok(v);
    assert.match(v.version, /^\d{20}$/);
    assert.match(v.page.updated_at, /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$/);
    assert.deepEqual({ ...v.page, updated_at: "" }, { slug: s, ...INPUT, updated_at: "" });
    assert.deepEqual(await store.get(s), v, "the read back differs from the write's answer");
    assert.equal(await store.published(s), null, "a draft was served");
    assert.equal(await store.create(s, { ...INPUT, title: "Again" }), null);
    assert.equal((await store.get(s))?.page.title, "T");
  });

  it("replaces with the current version, moving updated_at and the version on; refuses a stale one or a page that's gone", async () => {
    const store = new OracleStore(await pool(config()), config());
    const s = slug();
    const first = (await store.create(s, INPUT))!;
    const second = await store.replace(s, { ...INPUT, title: "Published", published: true }, first.version);
    assert.ok(second);
    assert.ok(second.version > first.version, `${second.version} isn't after ${first.version}`);
    assert.ok(second.page.updated_at >= first.page.updated_at);
    assert.equal((await store.published(s))?.title, "Published");
    // The other tab, with the first version: refused, nothing changed.
    assert.equal(await store.replace(s, { ...INPUT, title: "Lost" }, first.version), null);
    assert.equal((await store.get(s))?.page.title, "Published");
    // Unpublished: no longer served.
    const third = (await store.replace(s, INPUT, second.version))!;
    assert.equal(await store.published(s), null);
    assert.equal(await store.replace(slug(), INPUT, third.version), null, "a replacement created a page");
  });

  it("moves the version on even when the clock gives the same or an earlier time", async () => {
    const store = new OracleStore(await pool(config()), config());
    const s = slug();
    await store.create(s, INPUT);
    // A page last written in the future, as after the clock steps back.
    await admin((c) => c.execute("update svc_pages.pages set updated_at = systimestamp + interval '1' hour where slug = :s",
      { s }, { autoCommit: true }));
    const before = (await store.get(s))!;
    const after = (await store.replace(s, INPUT, before.version))!;
    assert.ok(after.version > before.version, `${after.version} isn't after ${before.version}`);
  });

  it("lets one of two writes from the same version through, at the same moment", async () => {
    const cfg = config();
    const store = new OracleStore(await pool(cfg), cfg);
    const s = slug();
    const v = (await store.create(s, INPUT))!;
    const results = await Promise.all([
      store.replace(s, { ...INPUT, title: "A" }, v.version),
      store.replace(s, { ...INPUT, title: "B" }, v.version),
    ]);
    const won = results.filter((r) => r !== null);
    assert.equal(won.length, 1, "both writes went through: one was lost");
    assert.equal((await store.get(s))?.page.title, won[0]!.page.title);
  });

  it("deletes with the current version; a stale one is 'changed', a page that's gone 'missing'", async () => {
    const store = new OracleStore(await pool(config()), config());
    const s = slug();
    const first = (await store.create(s, INPUT))!;
    const second = (await store.replace(s, INPUT, first.version))!;
    assert.equal(await store.remove(s, first.version), "changed");
    assert.ok(await store.get(s));
    assert.equal(await store.remove(s, second.version), "deleted");
    assert.equal(await store.get(s), null);
    assert.equal(await store.remove(s, second.version), "missing");
  });

  it("writes the longest page, 200,000 multibyte characters, whole", async () => {
    const store = new OracleStore(await pool(config()), config());
    const s = slug();
    const markdown = "한😀".repeat(100_000); // 200,000 code points; 700,000 bytes in UTF-8
    const v = (await store.create(s, { ...INPUT, markdown, published: true }))!;
    assert.equal((await store.get(s))?.page.markdown, markdown);
    assert.equal((await store.published(s))?.markdown, markdown);
    const replaced = (await store.replace(s, { ...INPUT, markdown: markdown + "!", published: true }, v.version))!;
    assert.equal((await store.get(s))?.page.markdown, markdown + "!");
    assert.equal(replaced.page.markdown.length, markdown.length + 1);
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
