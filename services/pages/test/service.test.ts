// The routes behind the real token check, with tokens signed by a test key
// served as a JWKS, and an in-memory store (the database's own tests are in
// test-db/).
import assert from "node:assert/strict";
import { createServer, type Server } from "node:http";
import type { AddressInfo } from "node:net";
import { after, before, describe, it } from "node:test";
import { exportJWK, generateKeyPair, SignJWT, type CryptoKey } from "jose";
import type { Page, PageSummary } from "../contract/contract.ts";
import { type Store, Unavailable } from "../src/db.ts";
import { loadContract } from "../src/platform/http.ts";
import { Checker, Keys, type TokenConfig } from "../src/platform/token.ts";
import { handler } from "../src/service.ts";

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

class MemoryStore implements Store {
  pages = new Map<string, { page: Page; published: boolean }>([
    ["about", { page: ABOUT, published: true }],
    ["draft", { page: { ...ABOUT, slug: "draft", title: "Draft" }, published: false }],
  ]);
  down = false;
  asked: string[] = [];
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

async function call(method: string, path: string, auth?: string) {
  const r = await fetch(base + path, { method, headers: auth ? { Authorization: auth } : {} });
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
      // The old paths, and editing's, not yet built: nothing public there.
      ["GET", "/pages"], ["GET", "/pages/about"], ["GET", "/all/about"]] as const) {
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
    for (const path of ["/nope", "/pages", "/pages/about", "/all/about"]) {
      r = await call("GET", path, auth);
      assert.equal(r.status, 404, path);
    }
  });
});
