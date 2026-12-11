// node-oracledb (thin) over DRCP: two requests at once, then 30 one at a time, then idle with the pool open.
const oracledb = require('oracledb');
oracledb.connectionClass = 'NAMUROH_DRCP';
const boundary = process.env.DRCP_BOUNDARY ? `(POOL_BOUNDARY=${process.env.DRCP_BOUNDARY})` : '';
const dsn = process.env.DB_DSN.replace(/\(\s*connect_data\s*=/i, '(CONNECT_DATA=(SERVER=POOLED)' + boundary);
(async () => {
  const pool = await oracledb.createPool({ user: process.env.DRCP_USER, password: process.env.DRCP_PASSWORD,
    connectString: dsn, poolMin: 0, poolMax: 2, poolIncrement: 1 });
  await Promise.all([0, 1].map(async () => {
    const c = await pool.getConnection();
    await c.execute('begin dbms_session.sleep(1); end;');
    await c.close();
  }));
  const ts = [];
  for (let i = 0; i < 30; i++) {
    const t = performance.now();
    const c = await pool.getConnection();
    await c.execute('select 1 from dual');
    await c.close();
    ts.push(performance.now() - t);
  }
  ts.sort((a, b) => a - b);
  console.log(`node-oracledb ${oracledb.versionString} (thin: ${oracledb.thin}): median ${ts[15].toFixed(1)} ms over 30 requests (get, query, close)`);
  console.log('IDLE');
  await new Promise(r => setTimeout(r, 30000));
  const t = performance.now();
  try {
    const c = await pool.getConnection(); await c.execute('select 1 from dual'); await c.close();
    console.log(`after idle: a request succeeded in ${(performance.now() - t).toFixed(1)} ms`);
  } catch (e) { console.log('after idle: error:', e.message.split('\n')[0]); }
  await pool.close(0);
})().catch(e => { console.log('error:', e.message.split('\n')[0]); process.exit(1); });
