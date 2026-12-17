"""Local data only: the local stack's and the tests' rows that production
must never hold. Runs after the migrations, in the migrate image (compose.yaml's
`fixtures`), never in a release: deploy/release/compose.yaml has no such
service, and nothing under migrations/ points here.

Each <schema>.sql here runs as that schema's owner, with the password the
migrations got (MIG_<SCHEMA>_PASSWORD_FILE), one statement per file,
committed. Run again, it changes nothing more.
"""
import os
import pathlib
import sys

import oracledb

HERE = pathlib.Path(__file__).parent
DSN = os.environ["DB_DSN"]

for f in sorted(HERE.glob("*.sql")):
    schema = f.stem
    secret = os.environ.get(f"MIG_{schema.upper()}_PASSWORD_FILE")
    if not secret:
        sys.exit(f"fixtures: no MIG_{schema.upper()}_PASSWORD_FILE for {f.name}")
    sql = "\n".join(l for l in f.read_text().splitlines() if not l.lstrip().startswith("--")).strip().rstrip(";")
    with oracledb.connect(user=schema, password=pathlib.Path(secret).read_text().strip(), dsn=DSN) as conn:
        with conn.cursor() as cur:
            cur.execute(sql)
            print(f"fixtures: {f.name}, {cur.rowcount} rows")
        conn.commit()
