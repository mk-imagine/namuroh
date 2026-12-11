"""S0 pass check: connect to the cloud database as ADMIN over TLS and report
what the session sees. Reads ADB_DSN and ADB_ADMIN_PASSWORD from the
environment; exits 0 only if the session's protocol is tcps."""
import os
import sys

import oracledb

conn = oracledb.connect(
    user="admin",
    password=os.environ["ADB_ADMIN_PASSWORD"],
    dsn=os.environ["ADB_DSN"],
)
print(f"driver: python-oracledb {oracledb.__version__}, thin={conn.thin}")
print(f"server: {conn.version}")
with conn.cursor() as cur:
    cur.execute("select banner_full from v$version")
    print(cur.fetchone()[0])
    cur.execute(
        "select sys_context('USERENV','NETWORK_PROTOCOL'),"
        " sys_context('USERENV','SERVICE_NAME'),"
        " sys_context('USERENV','IP_ADDRESS') from dual"
    )
    proto, service, client_ip = cur.fetchone()
print(f"protocol={proto} service={service} client_ip={client_ip}")
ok = (proto or "").lower() == "tcps"
print("PASS" if ok else "FAIL: not a TLS session")
sys.exit(0 if ok else 1)
