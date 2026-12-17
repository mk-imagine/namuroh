// What a node-oracledb (thin) pool holds, counted from a separate admin
// connection in v$session (#193).
//
//   node pools.js run NAME...   the named experiments (EXPERIMENTS below)
//   node pools.js full          the pool when the whole PDB is full (DPY-4011)
//   node pools.js drcp          pooled (DRCP) sessions against the cap
//
// Each line printed is one JSON record. IDLE scales the idle phase (seconds).
import oracledb from "oracledb";

const env = process.env;
const DSN = env.DB_DSN;
const ADMIN = { user: env.ADMIN_USER ?? "system", password: env.ADMIN_PASSWORD, connectString: DSN };
const USER = env.POOL_USER ?? "pool_node";
const PASSWORD = env.POOL_PASSWORD ?? "Pool_spike_1";
const CAP = Number(env.CAP ?? 2);
const IDLE = Number(env.IDLE ?? 180);
const T0 = Date.now();
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function log(rec) {
  console.log(JSON.stringify({ t: Math.round((Date.now() - T0) / 100) / 10, driver: "node", ...rec }));
}

// Counts USER's sessions from its own admin connection.
async function counter() {
  const conn = await oracledb.getConnection(ADMIN);
  const count = async () =>
    (await conn.execute("select count(*) from v$session where username = :u", [USER.toUpperCase()])).rows[0][0];
  return { conn, count };
}

async function sampleWhile(count, fn) {
  let peak = 0;
  let stop = false;
  const sampler = (async () => {
    while (!stop) {
      peak = Math.max(peak, await count());
      await sleep(200);
    }
  })();
  try {
    const out = await fn();
    stop = true;
    await sampler;
    return [peak, out];
  } finally {
    stop = true;
  }
}

// An error's first line and its cause's, without connection IDs.
function brief(e) {
  const lines = String(e.message).split("\n").filter((l) => l.trim())
    .map((l) => l.replace(/ ?\(CONNECTION_ID=[^)]*\)/, "").slice(0, 90));
  return lines.slice(0, 2).join(" / ");
}

// workers tasks, each taking a connection, querying, holding it hold ms and
// handing it back, rounds times.
async function load(pool, workers = 8, rounds = 3, hold = 1000) {
  let ok = 0;
  const errors = {};
  await Promise.all(
    Array.from({ length: workers }, async () => {
      for (let r = 0; r < rounds; r++) {
        let c;
        try {
          c = await pool.getConnection();
          await c.execute("select 1 from dual");
          await sleep(hold);
          ok++;
        } catch (e) {
          const msg = brief(e);
          errors[msg] = (errors[msg] ?? 0) + 1;
        } finally {
          if (c) await c.close();
        }
      }
    }),
  );
  return { ok, errors };
}

// Samples sessions with the pool untouched, then once after a single
// acquire and release (some pools purge idle connections only then), and
// again s after that.
async function idle(count, pool, name, seconds = IDLE, again = 0) {
  const start = Date.now();
  const samples = [];
  for (;;) {
    const el = (Date.now() - start) / 1000;
    if (el > seconds) break;
    samples.push([Math.round(el), await count(), pool.connectionsOpen]);
    await sleep(5000);
  }
  log({ exp: name, phase: "idle", samples });
  let error = null;
  try {
    const c = await pool.getConnection();
    await c.ping();
    await c.close();
  } catch (e) {
    error = brief(e);
  }
  await sleep(1000);
  log({ exp: name, phase: "after one acquire", sessions: await count(), opened: pool.connectionsOpen, error });
  if (again) {
    await sleep(again * 1000);
    log({ exp: name, phase: `idle ${again} s more`, sessions: await count(), opened: pool.connectionsOpen });
  }
}

const EXPERIMENTS = {
  // name: createPool settings
  "node-no-timeout": { poolMin: 0, poolMax: CAP, poolIncrement: 1, poolTimeout: 0 },
  "node-default": { poolMin: 0, poolMax: CAP, poolIncrement: 1 }, // poolTimeout defaults to 60
  "node-timeout": { poolMin: 0, poolMax: CAP, poolIncrement: 1, poolTimeout: 20 },
  "node-min1": { poolMin: 1, poolMax: CAP, poolIncrement: 1, poolTimeout: 20 },
  "node-over-cap": { poolMin: 0, poolMax: CAP + 2, poolIncrement: 1, poolTimeout: 20, queueTimeout: 5000 },
};

async function experiment(name) {
  const settings = EXPERIMENTS[name];
  const { conn, count } = await counter();
  log({ exp: name, settings, before: await count() });
  const pool = await oracledb.createPool({ user: USER, password: PASSWORD, connectString: DSN, ...settings });
  await sleep(2000);
  log({ exp: name, phase: "start", sessions: await count(), opened: pool.connectionsOpen });
  const t = Date.now();
  const [peak, { ok, errors }] = await sampleWhile(count, () => load(pool));
  log({
    exp: name, phase: "load", workers: 8, peak, ok, errors, seconds: (Date.now() - t) / 1000,
    after: await count(), opened: pool.connectionsOpen,
  });
  await idle(count, pool, name, IDLE, Math.min(IDLE, 60));
  await pool.close(0);
  await sleep(1000);
  log({ exp: name, phase: "closed", sessions: await count() });
  await conn.close();
}

// The whole PDB full: its sessions parameter set a few above those open, the
// rest taken by admin sessions, then the pool under load.
async function full() {
  const { conn, count } = await counter();
  const limit = (await conn.execute("select value from v$parameter where name = 'sessions'")).rows[0][0];
  const open = (await conn.execute(
    "select count(*) from v$session where con_id = sys_context('userenv', 'con_id')")).rows[0][0];
  await conn.execute(`alter system set sessions = ${open + 6} container = current`);
  let held = [];
  let err = null;
  try {
    for (let i = 0; i < 20; i++) {
      try {
        held.push(await oracledb.getConnection(ADMIN));
      } catch (e) {
        err = brief(e);
        break;
      }
    }
    await held.pop().close(); // one free, for one of the pool's two
    await sleep(1000);
    log({ exp: "node-full", phase: "filled", limit: open + 6, admin_held: held.length, refused_with: err });
    const pool = await oracledb.createPool({
      user: USER, password: PASSWORD, connectString: DSN,
      poolMin: 0, poolMax: CAP, poolIncrement: 1, poolTimeout: 20, queueTimeout: 5000,
    });
    let [peak, r] = await sampleWhile(count, () => load(pool, 4, 2));
    log({ exp: "node-full", phase: "load", peak, ...r, after: await count(), opened: pool.connectionsOpen });
    for (const c of held) await c.close();
    held = [];
    await sleep(1000);
    [peak, r] = await sampleWhile(count, () => load(pool, 4, 2));
    log({ exp: "node-full", phase: "load after freeing", peak, ...r, after: await count(), opened: pool.connectionsOpen });
    await idle(count, pool, "node-full", 45);
    await pool.close(0);
  } finally {
    for (const c of held) await c.close();
    await conn.execute(`alter system set sessions = ${limit} container = current`);
    await conn.close();
  }
}

// Pooled sessions (DRCP must already be started, by pools.py drcp).
async function drcp() {
  const { conn, count } = await counter();
  log({ exp: "drcp", phase: "before", sessions: await count() });
  const pooled = DSN.replace("(service_name=FREEPDB1)", "(service_name=FREEPDB1)(server=pooled)");
  oracledb.connectionClass = "SPIKE";
  const pool = await oracledb.createPool({
    user: USER, password: PASSWORD, connectString: pooled,
    poolMin: 0, poolMax: CAP + 2, poolIncrement: 1, poolTimeout: 20, queueTimeout: 5000,
  });
  const [peak, r] = await sampleWhile(count, () => load(pool, 4, 2));
  log({ exp: "drcp", phase: "load", max: CAP + 2, peak, ...r, after: await count(), opened: pool.connectionsOpen });
  const rows = (await conn.execute(
    "select server, status, count(*) from v$session where username = :u group by server, status",
    [USER.toUpperCase()])).rows;
  log({ exp: "drcp", phase: "v$session by server", rows });
  await idle(count, pool, "drcp", 30);
  await pool.close(0);
  await conn.close();
}

log({ phase: "versions", oracledb: oracledb.versionString, node: process.version, thin: oracledb.thin });
const [cmd, ...args] = process.argv.slice(2);
if (cmd === "run") {
  for (const name of args.length ? args : Object.keys(EXPERIMENTS)) await experiment(name);
} else if (cmd === "full") {
  await full();
} else if (cmd === "drcp") {
  await drcp();
}
