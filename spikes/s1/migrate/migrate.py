#!/usr/bin/env python3
"""S1 spike: per-schema migration runner (python-oracledb, thin mode).

Generalized from v1's tools/migration-runner/run.py. Differences from v1:

- One folder per schema. The runner connects as that folder's owner, so a
  migration can only touch its own schema (the admin folder is the exception:
  it runs as SYSTEM locally, ADMIN on Autonomous Database, and creates the
  service users).
- Applied files are recorded in SCHEMA_MIGRATIONS in the connected schema,
  with a SHA-256 of the file. Applied files are skipped; an applied file whose
  content changed is an error.
- `{{NAME}}` placeholders are filled from the environment variable MIG_NAME,
  so passwords and per-environment values (tablespace) never live in SQL
  files. The checksum and the printed previews use the unfilled text.
- Stops at the first failing statement. Oracle commits DDL implicitly, so a
  file that fails halfway leaves its earlier statements applied and is not
  recorded; keep each file small, ideally one DDL change.

Connection: DB_USER, DB_PASSWORD, DB_DSN. For mutual TLS to Autonomous
Database also set TNS_ADMIN (wallet directory) and DB_WALLET_PASSWORD.

Usage: python migrate.py <migrations-dir>
Exit codes: 0 success, 1 failure.
"""

from __future__ import annotations

import hashlib
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

import oracledb

PLACEHOLDER = re.compile(r"\{\{([A-Z0-9_]+)\}\}")
PLSQL_START = re.compile(
    r"^(BEGIN|DECLARE|CREATE\s+(OR\s+REPLACE\s+)?"
    r"(EDITIONABLE\s+|NONEDITIONABLE\s+)?"
    r"(PROCEDURE|FUNCTION|PACKAGE|TRIGGER|TYPE))\b",
    re.IGNORECASE,
)
SQLPLUS_DIRECTIVE = re.compile(
    r"^(SET |WHENEVER |PROMPT |SPOOL |SHOW ERR)", re.IGNORECASE
)


@dataclass
class Statement:
    text: str
    is_plsql: bool
    line_start: int


def split_statements(sql_text: str) -> list[Statement]:
    """Split an Oracle script: SQL ends with `;` at end of line, PL/SQL
    (anonymous blocks and stored units) ends with `/` on its own line."""
    statements: list[Statement] = []
    buffer: list[str] = []
    in_plsql = False
    collecting = False
    start = 0

    for idx, line in enumerate(sql_text.splitlines(), start=1):
        stripped = line.strip()
        if not collecting:
            if not stripped or stripped.startswith("--"):
                continue
            if SQLPLUS_DIRECTIVE.match(stripped):
                continue
            collecting = True
            start = idx
            in_plsql = bool(PLSQL_START.match(stripped))

        if in_plsql:
            if stripped == "/":
                statements.append(Statement("\n".join(buffer), True, start))
                buffer, in_plsql, collecting = [], False, False
            else:
                buffer.append(line)
            continue

        buffer.append(line)
        if stripped.endswith(";"):
            text = "\n".join(buffer).rstrip()[:-1].rstrip()
            if text:
                statements.append(Statement(text, False, start))
            buffer, collecting = [], False

    if any(l.strip() for l in buffer):
        statements.append(Statement("\n".join(buffer).rstrip(), in_plsql, start))
    return statements


def fill(text: str) -> str:
    def sub(m: re.Match[str]) -> str:
        name = "MIG_" + m.group(1)
        if name not in os.environ:
            raise KeyError(f"placeholder {m.group(0)} needs env var {name}")
        return os.environ[name]

    return PLACEHOLDER.sub(sub, text)


def connect() -> oracledb.Connection:
    tns_admin = os.environ.get("TNS_ADMIN")
    return oracledb.connect(
        user=os.environ["DB_USER"],
        password=os.environ["DB_PASSWORD"],
        dsn=os.environ["DB_DSN"],
        config_dir=tns_admin,
        wallet_location=tns_admin,
        wallet_password=os.environ.get("DB_WALLET_PASSWORD"),
    )


def ensure_tracking_table(cur: oracledb.Cursor) -> None:
    cur.execute(
        "select count(*) from user_tables where table_name = 'SCHEMA_MIGRATIONS'"
    )
    if cur.fetchone()[0] == 0:
        cur.execute(
            """
            create table schema_migrations (
                filename   varchar2(200) primary key,
                sha256     char(64) not null,
                applied_at timestamp default systimestamp not null
            )"""
        )


def main(directory: str) -> int:
    folder = Path(directory)
    files = sorted(folder.glob("*.sql"))
    if not files:
        print(f"error: no .sql files in {folder}", file=sys.stderr)
        return 1

    conn = connect()
    cur = conn.cursor()
    cur.execute("select user from dual")
    print(f"[{folder.name}] connected as {cur.fetchone()[0]}")
    ensure_tracking_table(cur)

    cur.execute("select filename, sha256 from schema_migrations")
    applied = dict(cur.fetchall())

    for path in files:
        raw = path.read_text()
        digest = hashlib.sha256(raw.encode()).hexdigest()
        if path.name in applied:
            if applied[path.name] != digest:
                print(f"  FAIL {path.name}: changed after it was applied")
                return 1
            print(f"  skip {path.name} (applied)")
            continue

        print(f"  run  {path.name}")
        for i, stmt in enumerate(split_statements(raw), start=1):
            preview = " ".join(stmt.text.split())[:90]
            try:
                cur.execute(fill(stmt.text))
            except oracledb.DatabaseError as e:
                (err,) = e.args
                print(f"    FAIL [{i}] L{stmt.line_start}: {preview}")
                print(f"         {err.message.strip()}")
                return 1
            print(f"    ok   [{i}] {preview}")

        cur.execute(
            "insert into schema_migrations (filename, sha256) values (:1, :2)",
            [path.name, digest],
        )
        conn.commit()

    print(f"[{folder.name}] up to date")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: migrate.py <migrations-dir>")
    sys.exit(main(sys.argv[1]))
