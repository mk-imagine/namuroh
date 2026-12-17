// The routes behind the real token check, with tokens signed by a test key
// served as a JWKS, and an in-memory store (the database's own tests are in
// test-db/).
import assert from "node:assert/strict";
import { createServer, type Server } from "node:http";
import type { AddressInfo } from "node:net";
import { after, before, describe, it } from "node:test";
import { exportJWK, generateKeyPair, SignJWT, type CryptoKey } from "jose";
import type { Page, PageInput, PageRecord, PageSummary } from "../contract/contract.ts";
import { type Removed, type Store, Unavailable, type Versioned } from "../src/db.ts";
import { loadContract } from "../src/platform/http.ts";
import { Checker, Keys, type TokenConfig } from "../src/platform/token.ts";
import { handler, MAX_BODY } from "../src/service.ts";

loadContract("contract/contract.json");

const ISSUER = "https://issuer.test/realms/namuroh";
const UID = "2b1f6a4e-8c3d-4f5a-9b7e-0d1c2e3f4a5b";
const ABOUT: Page = {
  slug: "about",
  title: "About",
  description: "A page.",
  markdown: "Some *text*.",
  updated_at: "2026-12-17T00:00:00.000Z",
};

// Each page with its version, a counter: every write takes the next one.
class MemoryStore implements Store {
  pages = new Map<string, { page: Page; published: boolean; version: string }>([
    ["about", { page: ABOUT, published: true, version: "1" }],
    ["draft", { page: { ...ABOUT, slug: "draft", title: "Draft" }, published: false, version: "2" }],
  ]);
  next = 3;
  down = false;
  asked: string[] = [];
  writes = 0;
  async published(slug: string): Promise<Page | null> {
    this.asked.push(slug);
    if (this.down) throw new Unavailable("down");
    const p = this.pages.get(slug);
    return p?.published ? p.page : null;
  }
  async list(): Promise<PageSummary[]> {
    if (this.down) throw new Unavailable("down");
    return [...this.pages.values()].map(({ page, published }) => ({
      slug: page.slug,
      title: page.title,
      published,
      updated_at: page.updated_at,
    }));
  }
  #versioned(slug: string): Versioned | null {
    const p = this.pages.get(slug);
    return p ? { page: { ...p.page, published: p.published }, version: p.version } : null;
  }
  #write(slug: string, input: PageInput): Versioned {
    this.writes++;
    const { title, description, markdown, published } = input;
    const updated_at = new Date(Date.UTC(2026, 11, 17, 0, 0, this.next)).toISOString();
    this.pages.set(slug, { page: { slug, title, description, markdown, updated_at }, published, version: String(this.next++) });
    return this.#versioned(slug)!;
  }
  async get(slug: string): Promise<Versioned | null> {
    this.asked.push(slug);
    if (this.down) throw new Unavailable("down");
    return this.#versioned(slug);
  }
  async create(slug: string, input: PageInput): Promise<Versioned | null> {
    if (this.down) throw new Unavailable("down");
    return this.pages.has(slug) ? null : this.#write(slug, input);
  }
  async replace(slug: string, input: PageInput, version: string): Promise<Versioned | null> {
    if (this.down) throw new Unavailable("down");
    return this.pages.get(slug)?.version === version ? this.#write(slug, input) : null;
  }
  async remove(slug: string, version: string): Promise<Removed> {
    if (this.down) throw new Unavailable("down");
    const p = this.pages.get(slug);
    if (!p) return "missing";
    if (p.version !== version) return "changed";
    this.writes++;
    this.pages.delete(slug);
    return "deleted";
  }
}

let key: CryptoKey;
let keyServer: Server;
let service: Server;
let base: string;
const store = new MemoryStore();

async function token(claims: Record<string, unknown> = {}, aud = "pages"): Promise<string> {
  return new SignJWT({ namuroh_uid: UID, groups: ["admin"], ...claims })
    .setProtectedHeader({ alg: "RS256", kid: "k1" })
    .setIssuer(ISSUER)
    .setAudience(aud)
    .setExpirationTime("5m")
    .sign(key);
}

async function call(method: string, path: string, auth?: string, body?: unknown, headers: Record<string, string> = {}) {
  const h: Record<string, string> = { ...headers };
  if (auth) h.Authorization = auth;
  let data: string | undefined;
  if (body !== undefined) {
    data = typeof body === "string" ? body : JSON.stringify(body);
    h["Content-Type"] = "application/json";
  }
  const r = await fetch(base + path, { method, headers: h, body: data });
  const text = await r.text();
  return { status: r.status, headers: r.headers, body: text ? JSON.parse(text) : null };
}

before(async () => {
  const pair = await generateKeyPair("RS256");
  key = pair.privateKey;
  const jwk = { ...(await exportJWK(pair.publicKey)), kid: "k1", alg: "RS256", use: "sig" };
  keyServer = createServer((_req, res) => res.end(JSON.stringify({ keys: [jwk] })));
  await new Promise<void>((r) => keyServer.listen(0, "127.0.0.1", r));
  const cfg: TokenConfig = {
    issuer: ISSUER,
    keysUrl: `http://127.0.0.1:${(keyServer.address() as AddressInfo).port}/`,
    audience: "pages",
    group: "admin",
    leewaySeconds: 5,
  };
  const keys = new Keys(cfg.keysUrl);
  await keys.refresh();
  const handle = handler(store, new Checker(cfg, keys));
  service = createServer((req, res) => void handle(req, res));
  await new Promise<void>((r) => service.listen(0, "127.0.0.1", r));
  base = `http://127.0.0.1:${(service.address() as AddressInfo).port}`;
});

after(() => {
  service.close();
  keyServer.close();
});

describe("GET /published/{slug}, public", () => {
  it("answers a published page with no token", async () => {
    const r = await call("GET", "/published/about");
    assert.equal(r.status, 200);
    assert.deepEqual(r.body, ABOUT);
    assert.equal(r.headers.get("cache-control"), "no-cache");
    assert.equal(r.headers.get("content-type"), "application/json");
  });

  it("ignores a token, even a bad one: the answer is the same for everyone", async () => {
    const r = await call("GET", "/published/about", "Bearer not-a-token");
    assert.equal(r.status, 200);
  });

  it("answers HEAD with the headers and no body", async () => {
    const r = await call("HEAD", "/published/about");
    assert.equal(r.status, 200);
    assert.equal(r.body, null);
    assert.ok(Number(r.headers.get("content-length")) > 0);
  });

  it("answers 404 for a page that doesn't exist, and for a draft", async () => {
    for (const slug of ["no-such-page", "draft"]) {
      const r = await call("GET", `/published/${slug}`);
      assert.equal(r.status, 404, slug);
      assert.deepEqual(r.body, { error: "no such page" });
    }
  });

  it("answers 400 for a slug that breaks the contract, reserved ones included, without asking the store", async () => {
    store.asked = [];
    const bad = ["admin", "me", "api", "login", "assets", "quakes", "About", "a_b", "a--b", "-a", "a-", "a".repeat(65),
      "%E0%A4%A", "a%2Fb", "%20about"];
    for (const slug of bad) {
      const r = await call("GET", `/published/${slug}`);
      assert.equal(r.status, 400, slug);
      assert.deepEqual(r.body, { error: "not a page's address" });
    }
    assert.deepEqual(store.asked, []);
  });

  it("answers 503 when the database gives no connection", async () => {
    store.down = true;
    try {
      const r = await call("GET", "/published/about");
      assert.equal(r.status, 503);
      assert.deepEqual(r.body, { error: "the database is unavailable" });
    } finally {
      store.down = false;
    }
  });
});

describe("everything else needs a token", () => {
  it("refuses GET /all, other methods on a page, and unknown paths without one, with 401 and Bearer", async () => {
    for (const [method, path] of [["GET", "/all"], ["PUT", "/published/about"], ["DELETE", "/published/about"],
      ["GET", "/"], ["GET", "/published/about/x"], ["GET", "/healthz"],
      // The old paths, and editing's: nothing public there.
      ["GET", "/pages"], ["GET", "/pages/about"], ["GET", "/all/about"], ["PUT", "/all/about"],
      ["DELETE", "/all/about"]] as const) {
      const r = await call(method, path);
      assert.equal(r.status, 401, `${method} ${path}`);
      assert.equal(r.headers.get("www-authenticate"), "Bearer");
      assert.deepEqual(r.body, { error: "no bearer token" });
    }
  });

  it("refuses another audience (401) and a user outside the admin group (403)", async () => {
    assert.equal((await call("GET", "/all", `Bearer ${await token({}, "whoami")}`)).status, 401);
    const r = await call("GET", "/all", `Bearer ${await token({ groups: ["whoami"] })}`);
    assert.equal(r.status, 403);
    assert.deepEqual(r.body, { error: "not allowed" });
  });

  it("lists every page, drafts included, to the admin group, uncached", async () => {
    const r = await call("GET", "/all", `Bearer ${await token()}`);
    assert.equal(r.status, 200);
    assert.equal(r.headers.get("cache-control"), "no-store");
    assert.deepEqual(
      r.body.pages.map((p: PageSummary) => [p.slug, p.published]),
      [["about", true], ["draft", false]],
    );
  });

  it("answers 405 with Allow for a method a known path doesn't take, and 404 for an unknown path", async () => {
    const auth = `Bearer ${await token()}`;
    let r = await call("POST", "/all", auth);
    assert.equal(r.status, 405);
    assert.equal(r.headers.get("allow"), "GET");
    r = await call("PUT", "/published/about", auth);
    assert.equal(r.status, 405);
    assert.equal(r.headers.get("allow"), "GET, HEAD");
    r = await call("POST", "/all/about", auth);
    assert.equal(r.status, 405);
    assert.equal(r.headers.get("allow"), "GET, PUT, DELETE");
    for (const path of ["/nope", "/pages", "/pages/about", "/all/about/x"]) {
      r = await call("GET", path, auth);
      assert.equal(r.status, 404, path);
    }
  });
});

const PAGE: PageInput = { title: "New", description: "A new page.", markdown: "# One\n\nText.", published: false };

async function admin(): Promise<string> {
  return `Bearer ${await token()}`;
}

describe("editing, /all/{slug}, for the admin group", () => {
  it("refuses every method without the admin group (403), before reading a body or touching the store", async () => {
    const outside = `Bearer ${await token({ groups: ["whoami"] })}`;
    const writes = store.writes;
    store.asked = [];
    for (const [method, body] of [["GET", undefined], ["PUT", PAGE], ["DELETE", undefined]] as const) {
      const r = await call(method, "/all/about", outside, body, { "If-Match": '"1"' });
      assert.equal(r.status, 403, method);
      assert.deepEqual(r.body, { error: "not allowed" });
    }
    assert.equal(store.writes, writes);
    assert.deepEqual(store.asked, []);
  });

  it("answers one page, a draft too, with its Markdown and ETag, uncached; 404 for none", async () => {
    const r = await call("GET", "/all/draft", await admin());
    assert.equal(r.status, 200);
    assert.equal(r.headers.get("etag"), '"2"');
    assert.equal(r.headers.get("cache-control"), "no-store");
    assert.deepEqual(r.body, { ...ABOUT, slug: "draft", title: "Draft", published: false } satisfies PageRecord);
    assert.equal((await call("GET", "/all/no-such-page", await admin())).status, 404);
  });

  it("answers 400 for a slug that breaks the contract, on every method, without asking the store", async () => {
    store.asked = [];
    for (const method of ["GET", "PUT", "DELETE"]) {
      for (const slug of ["admin", "api", "About", "a_b", "a".repeat(65), "%E0%A4%A"]) {
        const r = await call(method, `/all/${slug}`, await admin(), method === "PUT" ? PAGE : undefined, { "If-None-Match": "*" });
        assert.equal(r.status, 400, `${method} ${slug}`);
      }
    }
    assert.deepEqual(store.asked, []);
  });

  it("creates with If-None-Match: * (201 and an ETag), as a draft never served, and refuses a second create (412)", async () => {
    const auth = await admin();
    let r = await call("PUT", "/all/created", auth, PAGE, { "If-None-Match": "*" });
    assert.equal(r.status, 201);
    const etag = r.headers.get("etag");
    assert.match(etag ?? "", /^"\d+"$/);
    assert.equal(r.headers.get("cache-control"), "no-store");
    assert.deepEqual({ ...r.body, updated_at: undefined }, { ...PAGE, slug: "created", updated_at: undefined });
    assert.equal((await call("GET", "/published/created")).status, 404, "a draft was served");
    r = await call("GET", "/all/created", auth);
    assert.equal(r.headers.get("etag"), etag);
    r = await call("PUT", "/all/created", auth, { ...PAGE, title: "Again" }, { "If-None-Match": "*" });
    assert.equal(r.status, 412);
    assert.equal((await call("GET", "/all/created", auth)).body.title, "New");
  });

  it("replaces with the current ETag (200, a new ETag and time), publishes, and refuses a stale ETag (412)", async () => {
    const auth = await admin();
    const created = await call("PUT", "/all/replaced", auth, PAGE, { "If-None-Match": "*" });
    const first = created.headers.get("etag")!;
    let r = await call("PUT", "/all/replaced", auth, { ...PAGE, title: "Published", published: true }, { "If-Match": first });
    assert.equal(r.status, 200);
    const second = r.headers.get("etag")!;
    assert.notEqual(second, first);
    assert.notEqual(r.body.updated_at, created.body.updated_at);
    assert.equal(r.body.published, true);
    r = await call("GET", "/published/replaced");
    assert.equal(r.status, 200);
    assert.equal(r.body.title, "Published");
    // The other tab, still holding the first ETag: refused, nothing changed.
    r = await call("PUT", "/all/replaced", auth, { ...PAGE, title: "Lost" }, { "If-Match": first });
    assert.equal(r.status, 412);
    assert.deepEqual(r.body, { error: "the page changed since it was loaded" });
    assert.equal((await call("GET", "/all/replaced", auth)).body.title, "Published");
    // Unpublished: the public read answers 404 again.
    r = await call("PUT", "/all/replaced", auth, { ...PAGE, published: false }, { "If-Match": second });
    assert.equal(r.status, 200);
    assert.equal((await call("GET", "/published/replaced")).status, 404);
  });

  it("refuses a replacement of a page that's gone (412), not creating it", async () => {
    const r = await call("PUT", "/all/never-made", await admin(), PAGE, { "If-Match": '"1"' });
    assert.equal(r.status, 412);
    assert.equal((await call("GET", "/all/never-made", await admin())).status, 404);
  });

  it("refuses a write with no condition (428), and malformed or doubled conditions (400)", async () => {
    const auth = await admin();
    const writes = store.writes;
    let r = await call("PUT", "/all/about", auth, PAGE);
    assert.equal(r.status, 428);
    r = await call("PUT", "/all/fresh-page", auth, PAGE);
    assert.equal(r.status, 428, "an unconditional create");
    r = await call("DELETE", "/all/about", auth);
    assert.equal(r.status, 428);
    const malformed: Record<string, string>[] = [{ "If-Match": "1" }, { "If-Match": "*" }, { "If-Match": 'W/"1"' },
      { "If-Match": '"1", "2"' }, { "If-None-Match": '"1"' }, { "If-Match": '"1"', "If-None-Match": "*" }];
    for (const headers of malformed) {
      r = await call("PUT", "/all/about", auth, PAGE, headers);
      assert.equal(r.status, 400, JSON.stringify(headers));
    }
    r = await call("DELETE", "/all/about", auth, undefined, { "If-Match": "*" });
    assert.equal(r.status, 400);
    assert.equal(store.writes, writes);
  });

  it("deletes with the current ETag (204), refuses a stale one (412), and answers 404 for none", async () => {
    const auth = await admin();
    const created = await call("PUT", "/all/deleted", auth, PAGE, { "If-None-Match": "*" });
    const etag = created.headers.get("etag")!;
    await call("PUT", "/all/deleted", auth, PAGE, { "If-Match": etag });
    let r = await call("DELETE", "/all/deleted", auth, undefined, { "If-Match": etag });
    assert.equal(r.status, 412, "a stale ETag deleted the page");
    const current = (await call("GET", "/all/deleted", auth)).headers.get("etag")!;
    r = await call("DELETE", "/all/deleted", auth, undefined, { "If-Match": current });
    assert.equal(r.status, 204);
    assert.equal(r.body, null);
    assert.equal((await call("GET", "/all/deleted", auth)).status, 404);
    for (const headers of [{ "If-Match": current }, {}] as Record<string, string>[]) {
      r = await call("DELETE", "/all/deleted", auth, undefined, headers);
      assert.equal(r.status, 404, JSON.stringify(headers));
    }
  });

  it("refuses a body that breaks the contract (400), whatever the conditions, and writes nothing", async () => {
    const auth = await admin();
    const writes = store.writes;
    const bad: unknown[] = ["null", "[]", '"text"', "{not json", "", '{"a":1}{"a":1}', { ...PAGE, title: "" },
      { ...PAGE, title: "a".repeat(201) }, { ...PAGE, description: "a".repeat(301) }, { ...PAGE, markdown: "" },
      { ...PAGE, markdown: "a".repeat(200_001) }, { ...PAGE, published: "true" }, { ...PAGE, published: null },
      { title: "t", description: "d", markdown: "m" }];
    for (const body of bad) {
      for (const headers of [{ "If-None-Match": "*" }, { "If-Match": '"1"' }, {}] as Record<string, string>[]) {
        const r = await call("PUT", "/all/about", auth, body, headers);
        assert.equal(r.status, 400, `${JSON.stringify(body).slice(0, 60)} ${JSON.stringify(headers)}`);
        assert.equal(typeof r.body.error, "string");
      }
    }
    // Not UTF-8.
    const r = await fetch(`${base}/all/about`, {
      method: "PUT",
      headers: { Authorization: auth, "Content-Type": "application/json", "If-None-Match": "*" },
      body: Buffer.from([0x7b, 0x22, 0xff, 0x22, 0x7d]),
    });
    assert.equal(r.status, 400);
    assert.equal(store.writes, writes);
  });

  it("takes the longest page, 200,000 characters of 4-byte Markdown, and ignores fields it doesn't know", async () => {
    const auth = await admin();
    const markdown = "😀".repeat(200_000); // 800,000 bytes in UTF-8; 400,000 UTF-16 units, 200,000 code points
    const r = await call("PUT", "/all/longest", auth, { ...PAGE, markdown, a_field_from_the_future: 1 }, { "If-None-Match": "*" });
    assert.equal(r.status, 201);
    assert.equal(r.body.markdown, markdown);
    assert.equal(r.body.a_field_from_the_future, undefined);
  });

  it("refuses a body over 2 MiB with 413, before parsing it, and writes nothing", async () => {
    const auth = await admin();
    const writes = store.writes;
    // Valid JSON, padded past the limit with whitespace: only the size is wrong.
    const body = JSON.stringify(PAGE) + " ".repeat(MAX_BODY);
    const r = await call("PUT", "/all/about", auth, body, { "If-Match": '"1"' });
    assert.equal(r.status, 413);
    assert.deepEqual(r.body, { error: `the body is over ${MAX_BODY} bytes` });
    // Exactly at the limit is read.
    const at = JSON.stringify({ ...PAGE, title: "At" });
    const ok = await call("PUT", "/all/at-limit", auth, at + " ".repeat(MAX_BODY - Buffer.byteLength(at)), { "If-None-Match": "*" });
    assert.equal(ok.status, 201);
    assert.equal(store.writes, writes + 1);
  });

  it("answers 503 when the database gives no connection", async () => {
    store.down = true;
    try {
      const auth = await admin();
      assert.equal((await call("GET", "/all/about", auth)).status, 503);
      assert.equal((await call("PUT", "/all/about", auth, PAGE, { "If-Match": '"1"' })).status, 503);
      assert.equal((await call("DELETE", "/all/about", auth, undefined, { "If-Match": '"1"' })).status, 503);
    } finally {
      store.down = false;
    }
  });
});
