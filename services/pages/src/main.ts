// The pages service (Phase 2, Stage 2): the site's pages as Markdown in its
// own schema, served through the gateway. Node's own HTTP server (ADR 0008),
// ADR 0007's token check, the contract checked at runtime with Ajv, and a
// node-oracledb pool within its session cap (ADR 0010).
//   node src/main.ts               the service, on 8080
//   node src/main.ts healthcheck   exit 0 if it's up (Compose's check,
//                                  src/liveness.ts)
import { createServer } from "node:http";
import { dbConfigFromEnv, OracleStore, openPool } from "./db.ts";
import { loadContract } from "./platform/http.ts";
import { log } from "./platform/log.ts";
import { Checker, Keys, tokenConfigFromEnv } from "./platform/token.ts";
import { healthy, LIVENESS_HOST, LIVENESS_PORT, livenessServer } from "./liveness.ts";
import { HttpRenderer, renderUrlFromEnv } from "./render.ts";
import { handler } from "./service.ts";

const PORT = 8080;

if (process.argv[2] === "healthcheck") process.exit((await healthy()) ? 0 : 1);

const tokenCfg = tokenConfigFromEnv(process.env);
const dbCfg = dbConfigFromEnv(process.env);
const renderUrl = renderUrlFromEnv(process.env);
loadContract(process.env.CONTRACT_FILE ?? "contract/contract.json");

const keys = new Keys(tokenCfg.keysUrl);
await keys.refresh(); // so the first requests don't spend the unknown-key allowance
const pool = await openPool(dbCfg); // opens no session: poolMin is 0
const handle = handler(new OracleStore(pool, dbCfg), new Checker(tokenCfg, keys), new HttpRenderer(renderUrl));

const server = createServer({ requestTimeout: 15_000, headersTimeout: 5_000, keepAliveTimeout: 120_000 }, (req, res) => {
  void handle(req, res);
});
// The healthcheck's own listener, on loopback alone, unlogged.
livenessServer(() => server.listening).listen(LIVENESS_PORT, LIVENESS_HOST);
server.listen(PORT, () => log.info("pages listening", { port: PORT, schema: dbCfg.schema, pool_max: dbCfg.poolMax, render_url: renderUrl }));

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
