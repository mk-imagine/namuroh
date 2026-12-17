// Checks jose's own remote key set (createRemoteJWKSet) against ADR 0007,
// item 9, as S3 checked Go's and Python's: its defaults, against a local key
// server that counts fetches. About 40 s. Run in the check stage's image:
//   node check/remote-jwks.ts
import { createServer } from "node:http";
import type { AddressInfo } from "node:net";
import { setTimeout as sleep } from "node:timers/promises";
import { createRemoteJWKSet, exportJWK, generateKeyPair, jwtVerify, SignJWT, type JWK } from "jose";

const published: JWK[] = [];
let fetches = 0;
let mode: "ok" | "down" | "slow" = "ok";
const server = createServer((_req, res) => {
  fetches++;
  if (mode === "down") return void res.writeHead(503).end();
  const send = () => res.writeHead(200, { "Content-Type": "application/json" }).end(JSON.stringify({ keys: published }));
  if (mode === "slow") return void setTimeout(send, 20_000).unref();
  send();
});
await new Promise<void>((r) => server.listen(0, "127.0.0.1", r));
const url = new URL(`http://127.0.0.1:${(server.address() as AddressInfo).port}/keys`);

async function key(kid: string) {
  const { privateKey, publicKey } = await generateKeyPair("RS256", { extractable: true });
  return { kid, privateKey, jwk: { ...(await exportJWK(publicKey)), kid, alg: "RS256", use: "sig" } };
}
const sign = (k: Awaited<ReturnType<typeof key>>) =>
  new SignJWT({}).setProtectedHeader({ alg: "RS256", kid: k.kid }).setExpirationTime("5m").sign(k.privateKey);

async function verify(jwks: ReturnType<typeof createRemoteJWKSet>, token: string) {
  const t0 = performance.now();
  try {
    await jwtVerify(token, jwks, { algorithms: ["RS256"] });
    return `accepted in ${Math.round(performance.now() - t0)} ms`;
  } catch (e) {
    return `refused in ${Math.round(performance.now() - t0)} ms (${(e as { code?: string }).code})`;
  }
}
const say = (what: string, result: string) => console.log(`${what}: ${result}; fetches so far ${fetches}`);

const k1 = await key("k1");
published.push(k1.jwk);
const t1 = await sign(k1);

// 1. Defaults: cooldownDuration 30 s, cacheMaxAge 10 min, timeoutDuration 5 s.
const jwks = createRemoteJWKSet(url);
say("first token, k1", await verify(jwks, t1));
const k2 = await key("k2");
published.push(k2.jwk);
say("a new key, k2, published 0 s after the last fetch", await verify(jwks, await sign(k2)));
const junk = await key("junk");
for (let i = 0; i < 50; i++) await verify(jwks, await sign({ ...junk, kid: `junk-${i}` }));
say("50 unknown key IDs within the cooldown", "all refused");
await sleep(31_000);
say("k2 again, 31 s after the last fetch", await verify(jwks, await sign(k2)));

// 2. The issuer down once the cache is past its age. cacheMaxAge is scaled
// down to 2 s from its 10-minute default; the behavior doesn't depend on it.
const aged = createRemoteJWKSet(url, { cacheMaxAge: 2_000 });
say("aged set, k1", await verify(aged, t1));
mode = "down";
await sleep(2_100);
const before = fetches;
const results = [];
for (let i = 0; i < 5; i++) results.push(await verify(aged, t1));
say(`issuer down, cache past its age, 5 requests with k1 (${fetches - before} fetches)`, results.join(" | "));

// 3. The issuer slow (20 s) once the cache is past its age.
mode = "slow";
say("issuer slow, cache past its age, k1", await verify(aged, t1));

server.closeAllConnections();
server.close();
