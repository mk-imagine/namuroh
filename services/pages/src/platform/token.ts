// ADR 0007's token check, with jose for the JWT itself and a small key cache
// of our own (item 9). jose's createRemoteJWKSet isn't used: its cooldown for
// unknown key IDs counts from the last fetch of any kind, and once its cache
// is stale every request waits on a refetch and fails if the issuer is down
// (spikes/ts-service/check/remote-jwks.ts measures both). It moves to
// libs/typescript/ once a second TypeScript service checks tokens (ADR 0012).
import type { IncomingMessage } from "node:http";
import { setTimeout as sleep } from "node:timers/promises";
import { createLocalJWKSet, errors, jwtVerify, type JSONWebKeySet, type JWTVerifyGetKey } from "jose";
import { log } from "./log.ts";

// Limits from ADR 0007.
const MAX_LEEWAY_S = 30; // item 5
const DEFAULT_LEEWAY_S = 5;
const REFRESH_MS = 15 * 60_000; // item 9: on a timer, every 15 minutes or less
const UNKNOWN_KID_REFRESH_MS = 60_000; // item 9: at most once a minute, apart from the timer
const UNKNOWN_KID_WAIT_MS = 2_000; // item 9: a request never waits long for a refresh
const FETCH_TIMEOUT_MS = 10_000;

// A UUID in canonical form, lowercase, so one user has one spelling (item 6).
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

export interface TokenConfig {
  issuer: string;
  keysUrl: string;
  audience: string;
  group: string;
  leewaySeconds: number;
}

// Item 10: everything from configuration.
export function tokenConfigFromEnv(env: NodeJS.ProcessEnv): TokenConfig {
  const cfg = {
    issuer: env.TOKEN_ISSUER ?? "",
    keysUrl: env.TOKEN_KEYS_URL ?? "",
    audience: env.TOKEN_AUDIENCE ?? "",
    group: env.TOKEN_GROUP ?? "",
    leewaySeconds: DEFAULT_LEEWAY_S,
  };
  const missing = Object.entries(cfg).filter(([, v]) => v === "").map(([k]) => k);
  if (missing.length) throw new Error(`token check: no ${missing.join(", ")} configured`);
  if (cfg.leewaySeconds < 0 || cfg.leewaySeconds > MAX_LEEWAY_S) throw new Error("token check: leeway out of range");
  return cfg;
}

// The issuer's keys: fetched at start, refreshed on a timer, and on an unknown
// key ID at most once a minute, counted apart from the timer's refreshes.
export class Keys {
  #url: string;
  #local: JWTVerifyGetKey | undefined;
  #fetching: Promise<void> | undefined;
  #lastUnknownRefresh = -Infinity;

  constructor(url: string) {
    this.#url = url;
    setInterval(() => void this.refresh(), REFRESH_MS).unref();
  }

  // One fetch at a time; a failure keeps the keys already held.
  refresh(): Promise<void> {
    this.#fetching ??= (async () => {
      try {
        const resp = await fetch(this.#url, { signal: AbortSignal.timeout(FETCH_TIMEOUT_MS), redirect: "error" });
        if (resp.status !== 200) throw new Error(`HTTP ${resp.status}`);
        this.#local = createLocalJWKSet((await resp.json()) as JSONWebKeySet);
      } catch (e) {
        log.warn("refreshing the issuer's keys failed", { error: String(e) });
      } finally {
        this.#fetching = undefined;
      }
    })();
    return this.#fetching;
  }

  getKey: JWTVerifyGetKey = async (header, token) => {
    if (this.#local) {
      try {
        return await this.#local(header, token);
      } catch (e) {
        if (!(e instanceof errors.JWKSNoMatchingKey)) throw e;
      }
    }
    const now = Date.now();
    if (now - this.#lastUnknownRefresh < UNKNOWN_KID_REFRESH_MS) throw new errors.JWKSNoMatchingKey();
    this.#lastUnknownRefresh = now;
    await Promise.race([this.refresh(), sleep(UNKNOWN_KID_WAIT_MS, undefined, { ref: false })]);
    if (!this.#local) throw new errors.JWKSNoMatchingKey();
    return this.#local(header, token);
  };
}

export interface User {
  uid: string;
  groups: string[];
}

export type Checked = { user: User } | { status: 401 | 403; public: string; reason: string };

export class Checker {
  #cfg: TokenConfig;
  #keys: Keys;

  constructor(cfg: TokenConfig, keys: Keys) {
    this.#cfg = cfg;
    this.#keys = keys;
  }

  async check(req: IncomingMessage): Promise<Checked> {
    // Item 1: the Authorization header, scheme Bearer in any case (RFC 7235).
    const header = req.headers.authorization ?? "";
    const space = header.indexOf(" ");
    const token = space < 0 ? "" : header.slice(space + 1);
    if (space < 0 || header.slice(0, space).toLowerCase() !== "bearer" || token === "") {
      return { status: 401, public: "no bearer token", reason: "no bearer token" };
    }
    let payload;
    try {
      ({ payload } = await jwtVerify(token, this.#keys.getKey, {
        algorithms: ["RS256"], // item 2: no "none", no HMAC
        issuer: this.#cfg.issuer, // item 3: required and equal
        audience: this.#cfg.audience, // item 4: a string or an array
        requiredClaims: ["exp"], // item 5
        clockTolerance: this.#cfg.leewaySeconds,
      }));
    } catch (e) {
      // jose's messages name the claim, never the token's text (item 12).
      const code = e instanceof errors.JOSEError ? e.code : "ERR_UNKNOWN";
      return { status: 401, public: "invalid token", reason: `${code}: ${(e as Error).message}` };
    }
    // Item 8: namuroh_uid and groups are the only claims read past jose's checks.
    const uid = payload.namuroh_uid;
    if (typeof uid !== "string" || !UUID.test(uid)) {
      return { status: 401, public: "invalid token", reason: "namuroh_uid is missing or not a UUID" };
    }
    const groups = payload.groups;
    if (!Array.isArray(groups) || !groups.includes(this.#cfg.group)) {
      return { status: 403, public: "not allowed", reason: `not in group ${this.#cfg.group}` };
    }
    return { user: { uid, groups: groups.filter((g): g is string => typeof g === "string") } };
  }
}
