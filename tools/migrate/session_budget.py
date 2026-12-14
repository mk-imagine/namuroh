#!/usr/bin/env python3
"""The connection budget's check (ADR 0010, #61), against a database the
migrations were applied to.

The database allows 30 sessions: Keycloak pins 5, and 1 is kept free for ADMIN
and 2 for Oracle's own jobs, by the budget alone. That leaves 22 for the
services, so the caps of the services' runtime users must add up to 22 or
less. Each cap is its profile's SESSIONS_PER_USER, read from the database as
applied, so a later ALTER PROFILE or ALTER USER counts too.

It fails when:
- the services' caps add up to more than 22;
- a profile named svc_app_N doesn't cap at N;
- a user the migrations created has no profile from ADR 0010 (DEFAULT allows
  unlimited sessions).

Environment: DB_DSN, ADMIN_USER, ADMIN_PASSWORD, as for the runner.
Exit codes: 0 within the budget, 1 not.
"""

from __future__ import annotations

import os
import re
import sys

import oracledb

import rules

TOTAL = 30
KEYCLOAK, ADMIN_SEATS, ORACLE_SEATS = 5, 1, 2
SERVICES = TOTAL - KEYCLOAK - ADMIN_SEATS - ORACLE_SEATS  # 22

SERVICE_PROFILE = re.compile(r"^SVC_APP_([1-9][0-9]*)$")
# ADR 0010's other profiles, and their caps.
OTHER_PROFILES = {"SVC_OWNER": 1, "SVC_KEYCLOAK": 5, "ONE_SESSION": 1, "DB_BACKUP": 3}
# The database's own admin users, not created by the migrations: ADMIN on
# Autonomous Database (its seat is in the budget), PDBADMIN in Oracle Free.
IGNORED_USERS = {"ADMIN", "PDBADMIN"}

QUERY = """
select u.username, u.profile, p.limit
  from dba_users u
  join dba_profiles p on p.profile = u.profile and p.resource_name = 'SESSIONS_PER_USER'
 where u.oracle_maintained = 'N'
 order by u.username"""


def problems(conn: oracledb.Connection) -> tuple[list[str], int]:
    """What breaks the budget, and the services' total."""
    out: list[str] = []
    total = 0
    with conn.cursor() as cur:
        cur.execute(QUERY)
        rows = cur.fetchall()
    for user, profile, limit in rows:
        if user in IGNORED_USERS:
            continue
        m = SERVICE_PROFILE.match(profile)
        if m:
            cap = int(m.group(1))
            if limit != str(cap):
                out.append(f"profile {profile} caps sessions at {limit}, not {cap} as its name says")
            total += cap
        elif profile in OTHER_PROFILES:
            if limit != str(OTHER_PROFILES[profile]):
                out.append(f"profile {profile} caps sessions at {limit}, not {OTHER_PROFILES[profile]} (ADR 0010)")
        else:
            out.append(f"user {user} has profile {profile} (sessions: {limit}); every user needs one of "
                       f"ADR 0010's capped profiles: svc_app_N, {', '.join(p.lower() for p in OTHER_PROFILES)}")
    if total > SERVICES:
        out.append(f"the services' session caps add up to {total}, over the {SERVICES} the budget allows (ADR 0010)")
    return out, total


def main() -> int:
    env = rules.with_secret_files(os.environ)  # ADMIN_PASSWORD_FILE (ADR 0013)
    with oracledb.connect(user=env["ADMIN_USER"], password=env["ADMIN_PASSWORD"], dsn=env["DB_DSN"]) as conn:
        found, total = problems(conn)
    for p in found:
        print(f"session budget: {p}", file=sys.stderr)
    if found:
        return 1
    print(f"session budget: the services' caps add up to {total} of {SERVICES}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
