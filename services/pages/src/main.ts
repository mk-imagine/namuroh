// The pages service (Phase 2, Stage 2): the site's pages as Markdown in its
// own schema, served through the gateway. Node's own HTTP server (ADR 0008),
// ADR 0007's token check, the contract checked at runtime with Ajv, and a
// node-oracledb pool within its session cap (ADR 0010).
//   node src/main.ts               the service, on 8080
//   node src/main.ts healthcheck   exit 0 if it answers (Compose's check)
import { createServer } from "node:http";
import { dbConfigFromEnv, OracleStore, openPool } from "./db.ts";
import { loadContract } from "./platform/http.ts";
import { log } from "./platform/log.ts";
import { Checker, Keys, tokenConfigFromEnv } from "./platform/token.ts";
import { handler } from "./service.ts";

const PORT = 8080;

if (process.argv[2] === "healthcheck") {
  // Asks for the admin list without a token, and expects the token check's
  // 401: the server is up and routing, without touching the database.
  const r = await fetch(`http://127.0.0.1:${PORT}/pages`, { signal: AbortSignal.timeout(3_000) }).catch(() => null);
  process.exit(r?.status === 401 ? 0 : 1);
}

const tokenCfg = tokenConfigFromEnv(process.env);
const dbCfg = dbConfigFromEnv(process.env);
loadContract(process.env.CONTRACT_FILE ?? "contract/contract.json");

const keys = new Keys(tokenCfg.keysUrl);
await keys.refresh(); // so the first requests don't spend the unknown-key allowance
const pool = await openPool(dbCfg); // opens no session: poolMin is 0
const handle = handler(new OracleStore(pool, dbCfg), new Checker(tokenCfg, keys));

const server = createServer({ requestTimeout: 15_000, headersTimeout: 5_000, keepAliveTimeout: 120_000 }, (req, res) => {
  void handle(req, res);
});
server.listen(PORT, () => log.info("pages listening", { port: PORT, schema: dbCfg.schema, pool_max: dbCfg.poolMax }));

// Finish what's in flight, then close the pool's sessions (ADR 0010).
for (const signal of ["SIGTERM", "SIGINT"] as const) {
  process.once(signal, () => {
    server.close(async () => {
      await pool.close(10);
      log.info("pages stopped cleanly");
      process.exit(0);
    });
    server.closeIdleConnections();
  });
}
