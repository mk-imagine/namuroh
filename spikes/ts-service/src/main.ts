// The spike's service: contracts/whoami served by Node's own HTTP server,
// with ADR 0007's token check, the contract's types (ADR 0008), each body
// checked at runtime (#48), and a node-oracledb pool (ADR 0010).
import { createServer, type IncomingMessage, type ServerResponse } from "node:http";
import type { Me, NewNote, Notes } from "../gen/contract.ts";
import { decode, loadContract, shape, writeError, writeJSON } from "./body.ts";
import { dbConfigFromEnv, openPool, Store, Unavailable } from "./db.ts";
import { log } from "./log.ts";
import { Checker, Keys, tokenConfigFromEnv, type User } from "./token.ts";

const PORT = 8080;

const tokenCfg = tokenConfigFromEnv(process.env);
const dbCfg = dbConfigFromEnv(process.env);
loadContract(process.env.CONTRACT_FILE ?? "contract/contract.json");
const isNewNote = shape<NewNote>("NewNote");

const keys = new Keys(tokenCfg.keysUrl);
await keys.refresh(); // so the first requests don't spend the unknown-key allowance
const checker = new Checker(tokenCfg, keys);
const pool = await openPool(dbCfg);
const store = new Store(pool, dbCfg.schema);

type Handler = (req: IncomingMessage, res: ServerResponse, user: User) => Promise<void>;

const routes: Record<string, Record<string, Handler>> = {
  "/me": {
    GET: async (_req, res, user) => {
      const me: Me = { namuroh_uid: user.uid, groups: user.groups };
      writeJSON(res, 200, me);
    },
  },
  "/notes": {
    GET: async (_req, res, user) => {
      const notes: Notes = { notes: await store.listNotes(user.uid) };
      writeJSON(res, 200, notes);
    },
    POST: async (req, res, user) => {
      const body = await decode(req, isNewNote);
      if (!body.ok) return writeError(res, 400, body.error);
      writeJSON(res, 201, await store.createNote(user.uid, body.value.text));
    },
  },
};

// Every path, unknown ones included, is behind the token check, as in whoami.
async function handle(req: IncomingMessage, res: ServerResponse): Promise<void> {
  const path = new URL(req.url ?? "/", "http://service").pathname;
  const checked = await checker.check(req);
  if (!("user" in checked)) {
    log.info("refused a request", { method: req.method, path, status: checked.status, reason: checked.reason });
    if (checked.status === 401) res.setHeader("WWW-Authenticate", "Bearer");
    return writeError(res, checked.status, checked.public);
  }
  const methods = routes[path];
  if (!methods) return writeError(res, 404, "not found");
  const handler = methods[req.method ?? ""];
  if (!handler) {
    res.setHeader("Allow", Object.keys(methods).join(", "));
    return writeError(res, 405, "method not allowed");
  }
  try {
    await handler(req, res, checked.user);
  } catch (e) {
    if (e instanceof Unavailable) return writeError(res, 503, "the database is unavailable");
    log.error("request failed", { method: req.method, path, error: String(e).split("\n")[0] });
    if (!res.headersSent) writeError(res, 500, "internal error");
  }
}

const server = createServer({ requestTimeout: 15_000, headersTimeout: 5_000, keepAliveTimeout: 120_000 }, (req, res) => {
  void handle(req, res);
});
server.listen(PORT, () => log.info("ts-service listening", { port: PORT, schema: dbCfg.schema, pool_max: dbCfg.poolMax }));

// Finish what's in flight, then close the pool's sessions (ADR 0010).
for (const signal of ["SIGTERM", "SIGINT"] as const) {
  process.once(signal, () => {
    server.close(async () => {
      await pool.close(10);
      log.info("ts-service stopped cleanly");
      process.exit(0);
    });
    server.closeIdleConnections();
  });
}
