// The pool (ADR 0002, ADR 0010): node-oracledb in thin mode, signed in as the
// runtime user, 0 to its cap, idle connections closed after 60 s, so a quiet
// service holds no sessions (#193). A full pool answers 503 after 5 s; a
// refused connection is retried for 3 s, then 503, as whoami does (#62).
import { readFileSync } from "node:fs";
import { setTimeout as sleep } from "node:timers/promises";
import oracledb from "oracledb";
import type { Page, PageSummary } from "../contract/contract.ts";
import { log } from "./platform/log.ts";

export const DEFAULT_POOL_MAX = 2; // profile svc_app_2 (migrations/_admin/036)
const MAX_POOL_MAX = 22; // the services' whole share (ADR 0010)
export const MAX_PAGES = 200; // the contract's Pages.maxItems

export class Unavailable extends Error {}

export interface DbConfig {
  connectString: string;
  user: string;
  password: string;
  schema: string;
  poolMax: number;
  // Fixed by ADR 0010; the database tests shorten them.
  poolTimeout: number; // seconds idle before a connection closes
  queueTimeout: number; // ms a request waits on a full pool, then 503
  retryFor: number; // ms a refused connection is retried, then 503
}

// NAME_FILE as production hands secrets over (ADR 0013), NAME otherwise; both
// set, or an empty file, is an error.
export function secret(env: NodeJS.ProcessEnv, name: string): string {
  const file = env[`${name}_FILE`];
  if (file && env[name]) throw new Error(`both ${name} and ${name}_FILE are set`);
  if (!file) return env[name] ?? "";
  const text = readFileSync(file, "utf8").replace(/\r?\n$/, "");
  if (text === "") throw new Error(`${name}_FILE ${file} is empty`);
  return text;
}

export function dbConfigFromEnv(env: NodeJS.ProcessEnv): DbConfig {
  const cfg = {
    connectString: env.DB_DSN ?? "",
    user: env.DB_USER ?? "",
    password: secret(env, "DB_PASSWORD"),
    schema: env.DB_SCHEMA ?? "",
  };
  for (const [k, v] of Object.entries(cfg)) if (v === "") throw new Error(`database: ${k} is not set`);
  if (!/^[a-z][a-z0-9_]{0,127}$/.test(cfg.schema)) throw new Error("DB_SCHEMA is not a lowercase schema name");
  const poolMax = env.DB_POOL_MAX ? Number(env.DB_POOL_MAX) : DEFAULT_POOL_MAX;
  if (!Number.isInteger(poolMax) || poolMax < 1 || poolMax > MAX_POOL_MAX) {
    throw new Error(`DB_POOL_MAX is outside 1 to ${MAX_POOL_MAX}`);
  }
  return { ...cfg, poolMax, poolTimeout: 60, queueTimeout: 5_000, retryFor: 3_000 };
}

// ADR 0010's TypeScript row, exactly.
export function poolAttributes(cfg: DbConfig): oracledb.PoolAttributes {
  return {
    user: cfg.user,
    password: cfg.password,
    connectString: cfg.connectString, // a full descriptor; tcps for the cloud
    poolMin: 0, // nothing opened until a request needs it
    poolMax: cfg.poolMax, // = the runtime user's SESSIONS_PER_USER
    poolIncrement: 1, // one session at a time
    poolTimeout: cfg.poolTimeout, // idle connections over poolMin closed after 60 s
    queueTimeout: cfg.queueTimeout, // a full pool: wait 5 s for a connection, then 503
    poolPingInterval: 60, // the default: check a connection idle over 60 s before use
  };
}

export function openPool(cfg: DbConfig): Promise<oracledb.Pool> {
  return oracledb.createPool(poolAttributes(cfg));
}

// Sign-in errors that waiting won't fix: a wrong password, a locked account,
// an expired password, no permission to sign in.
const NO_RETRY = new Set([1017, 28000, 28001, 1045]);

// A connection from the pool, retrying what a moment may fix: ORA-02391 at
// the profile's cap; NJS-500/NJS-521 and NJS-511/ORA-12523 when the database
// is full (ADR 0010). A pool full for queueTimeout (NJS-040) isn't retried.
async function connection(pool: oracledb.Pool, retryFor: number): Promise<oracledb.Connection> {
  const deadline = Date.now() + retryFor;
  let wait = 100;
  for (let attempt = 1; ; attempt++) {
    try {
      return await pool.getConnection();
    } catch (e) {
      const err = e as { errorNum?: number; code?: string; message: string };
      if (err.code === "NJS-040" || NO_RETRY.has(err.errorNum ?? 0) || Date.now() + wait > deadline) {
        log.warn("no database connection", { attempts: attempt, code: err.code, error: err.message.split("\n")[0] });
        throw new Unavailable(err.message);
      }
      log.info("the database refused a connection; retrying", { attempt, code: err.code });
      await sleep(wait);
      wait = Math.min(wait * 2, 1_000);
    }
  }
}

export interface Store {
  // A published page, or null: a draft is not found too.
  published(slug: string): Promise<Page | null>;
  // Every page, published or not, by slug, at most MAX_PAGES.
  list(): Promise<PageSummary[]>;
}

export class OracleStore implements Store {
  #pool: oracledb.Pool;
  #retryFor: number;
  #published: string;
  #list: string;

  constructor(pool: oracledb.Pool, cfg: DbConfig) {
    this.#pool = pool;
    this.#retryFor = cfg.retryFor;
    // The schema matched the pattern above, so it is safe in SQL text.
    this.#published = `select slug, title, description, markdown, updated_at
      from ${cfg.schema}.pages where slug = :slug and published`;
    this.#list = `select slug, title, published, updated_at from ${cfg.schema}.pages
      order by slug fetch first ${MAX_PAGES} rows only`;
  }

  async #with<T>(f: (conn: oracledb.Connection) => Promise<T>): Promise<T> {
    const conn = await connection(this.#pool, this.#retryFor);
    try {
      return await f(conn);
    } finally {
      await conn.close();
    }
  }

  published(slug: string): Promise<Page | null> {
    return this.#with(async (conn) => {
      const r = await conn.execute<[string, string, string, string, Date]>(
        this.#published,
        { slug },
        { outFormat: oracledb.OUT_FORMAT_ARRAY, fetchTypeHandler: clobAsString },
      );
      const row = r.rows?.[0];
      if (!row) return null;
      const [s, title, description, markdown, updated] = row;
      return { slug: s, title, description, markdown, updated_at: updated.toISOString() };
    });
  }

  list(): Promise<PageSummary[]> {
    return this.#with(async (conn) => {
      const r = await conn.execute<[string, string, boolean, Date]>(this.#list, {}, { outFormat: oracledb.OUT_FORMAT_ARRAY });
      return (r.rows ?? []).map(([slug, title, published, updated]) => ({
        slug,
        title,
        published,
        updated_at: updated.toISOString(),
      }));
    });
  }
}

// The Markdown is a CLOB: fetched as a string, in the same round trip.
function clobAsString(meta: oracledb.Metadata<unknown>): oracledb.FetchTypeResponse | undefined {
  return meta.dbType === oracledb.DB_TYPE_CLOB ? { type: oracledb.STRING } : undefined;
}
