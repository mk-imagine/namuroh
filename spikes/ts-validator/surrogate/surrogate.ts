// What node-oracledb (thin) stores for a lone surrogate, and what it reads
// back. Writes through the pages service's own store, as svc_pages_app.
import oracledb from "oracledb";
import { dbConfigFromEnv, OracleStore, openPool } from "/app/src/db.ts";

const cfg = dbConfigFromEnv(process.env);
const pool = await openPool(cfg);
const store = new OracleStore(pool, cfg);
const title = "a\ud800b";
const md = "x\udc00y😀z"; // a lone low surrogate, then a real pair
const v = await store.create("surrogate-check", { title, description: "d", markdown: md, published: true });
console.log("create:", v ? "ok" : "refused");
const back = await store.get("surrogate-check");
const show = (s: string) => [...s].map((c) => c.codePointAt(0)!.toString(16)).join(" ");
console.log("title sent:", show(title), "| read back:", show(back!.page.title));
console.log("markdown sent:", show(md), "| read back:", show(back!.page.markdown));
const c = await oracledb.getConnection({ user: process.env.ADMIN_USER, password: process.env.ADMIN_PASSWORD, connectString: process.env.DB_DSN });
const r = await c.execute<[string, string]>(
  "select dump(title, 16), rawtohex(utl_raw.cast_to_raw(dbms_lob.substr(markdown, 100, 1))) from svc_pages.pages where slug = 'surrogate-check'");
console.log("title bytes in the database:", r.rows![0]![0]);
console.log("markdown bytes in the database:", r.rows![0]![1]);
const cs = await c.execute("select value from nls_database_parameters where parameter in ('NLS_CHARACTERSET','NLS_NCHAR_CHARACTERSET')");
console.log("character sets:", JSON.stringify(cs.rows));
await c.close();
await pool.close(0);
