// The pool (ADR 0002, ADR 0010): node-oracledb in thin mode, signed in as the
// runtime user, 0 to its cap, idle connections closed after 60 s. How many
// sessions it really holds, idle and busy, is #193's measurement.
import { readFileSync } from "node:fs";
import { setTimeout as sleep } from "node:timers/promises";
import oracledb from "oracledb";
import type { Note } from "../gen/contract.ts";
import { log } from "./log.ts";

const DEFAULT_POOL_MAX = 2; // profile svc_app_2
const MAX_POOL_MAX = 22; // the services' whole share
const RETRY_FOR_MS = 3_000; // a refused connection is retried this long, then 503 (whoami: #62)
const MAX_NOTES = 100;

export class Unavailable extends Error {}

export interface DbConfig {
  connectString: string;
  user: string;
  password: string;
  schema: string;
  poolMax: number;
}

// DB_PASSWORD_FILE as in production (ADR 0013), DB_PASSWORD otherwise.
function secret(env: NodeJS.ProcessEnv, name: string): string {
  const file = env[`${name}_FILE`];
  return file ? readFileSync(file, "utf8").replace(/\n$/, "") : (env[name] ?? "");
}

export function dbConfigFromEnv(env: NodeJS.ProcessEnv): DbConfig {
  const cfg = {
    connectString: env.DB_DSN ?? "",
    user: env.DB_USER ?? "",
    password: secret(env, "DB_PASSWORD"),
    schema: env.DB_SCHEMA ?? "",
    poolMax: env.DB_POOL_MAX ? Number(env.DB_POOL_MAX) : DEFAULT_POOL_MAX,
  };
  for (const [k, v] of Object.entries(cfg)) if (v === "") throw new Error(`database: ${k} is not set`);
  if (!/^[a-z][a-z0-9_]{0,127}$/.test(cfg.schema)) throw new Error("DB_SCHEMA is not a lowercase schema name");
  if (!Number.isInteger(cfg.poolMax) || cfg.poolMax < 1 || cfg.poolMax > MAX_POOL_MAX) {
    throw new Error(`DB_POOL_MAX is outside 1 to ${MAX_POOL_MAX}`);
  }
  return cfg;
}

export function openPool(cfg: DbConfig): Promise<oracledb.Pool> {
  return oracledb.createPool({
    user: cfg.user,
    password: cfg.password,
    connectString: cfg.connectString, // a full descriptor; tcps for the cloud
    poolMin: 0, // nothing opened until a request needs it
    poolMax: cfg.poolMax, // = the runtime user's SESSIONS_PER_USER
    poolIncrement: 1, // one session at a time
    poolTimeout: 60, // idle connections over poolMin closed after 60 s
    queueTimeout: 5_000, // with the pool full, wait 5 s for a free connection, then 503
    poolPingInterval: 60, // the default: check a connection idle over 60 s before use
  });
}

// Sign-in errors that waiting won't fix: a wrong password, a locked account,
// an expired password.
const NO_RETRY = new Set([1017, 28000, 28001]);

async function connection(pool: oracledb.Pool): Promise<oracledb.Connection> {
  const deadline = Date.now() + RETRY_FOR_MS;
  let wait = 100;
  for (let attempt = 1; ; attempt++) {
    try {
      return await pool.getConnection();
    } catch (e) {
      const err = e as { errorNum?: number; code?: string; message: string };
      // NJS-040: the pool stayed full for queueTimeout. Not retried.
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

export class Store {
  #pool: oracledb.Pool;
  #list: string;
  #insert: string;

  constructor(pool: oracledb.Pool, schema: string) {
    this.#pool = pool;
    // schema matched the pattern above, so it is safe in SQL text. Binds
    // can't be named :uid, which Oracle reserves (ORA-01745).
    this.#list = `select id, text, created_at from ${schema}.notes where owner_uid = :owner
      order by created_at desc, id desc fetch first ${MAX_NOTES} rows only`;
    this.#insert = `insert into ${schema}.notes (owner_uid, text) values (:owner, :text)
      returning id, created_at into :id, :created`;
  }

  async listNotes(uid: string): Promise<Note[]> {
    const conn = await connection(this.#pool);
    try {
      const r = await conn.execute<[number, string, Date]>(this.#list, { owner: uid }, { outFormat: oracledb.OUT_FORMAT_ARRAY });
      return (r.rows ?? []).map(([id, text, created]) => ({ id, text, created_at: created.toISOString() }));
    } finally {
      await conn.close();
    }
  }

  async createNote(uid: string, text: string): Promise<Note> {
    const conn = await connection(this.#pool);
    try {
      const r = await conn.execute<unknown>(
        this.#insert,
        {
          owner: uid,
          text,
          id: { dir: oracledb.BIND_OUT, type: oracledb.NUMBER },
          created: { dir: oracledb.BIND_OUT, type: oracledb.DB_TYPE_TIMESTAMP_TZ },
        },
        { autoCommit: true },
      );
      const out = r.outBinds as { id: number[]; created: Date[] };
      const id = out.id[0];
      const created = out.created[0];
      if (id === undefined || created === undefined) throw new Error("the insert returned no row");
      return { id, text, created_at: created.toISOString() };
    } finally {
      await conn.close();
    }
  }
}
