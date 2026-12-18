"""The spike's throwaway schema, shaped as ADR 0002 and 0010 have it: an owner
(svc_quakes) holding the tables, a runtime user (svc_quakes_app) with
CREATE SESSION only and the schema privileges, on a profile capped at 3
(as svc_app_3 would be)."""
import os

import oracledb

DSN = os.environ["DB_DSN"]
if "ADMIN_PASSWORD_FILE" in os.environ:  # the root stack's, as a file (ADR 0013)
    os.environ["ADMIN_PASSWORD"] = open(os.environ["ADMIN_PASSWORD_FILE"]).read().strip()
ADMIN = dict(user="system", password=os.environ["ADMIN_PASSWORD"], dsn=DSN)
OWNER_PW, APP_PW = os.environ["OWNER_PASSWORD"], os.environ["APP_PASSWORD"]

with oracledb.connect(**ADMIN) as c, c.cursor() as cur:
    for sql in [
        "create profile quakes_cap_3 limit sessions_per_user 3 password_life_time unlimited failed_login_attempts unlimited",
        f'create user svc_quakes identified by "{OWNER_PW}" default tablespace users quota unlimited on users profile quakes_cap_3',
        "grant create session, create table, create sequence to svc_quakes",
        f'create user svc_quakes_app identified by "{APP_PW}" profile quakes_cap_3',
        "grant create session to svc_quakes_app",
    ]:
        cur.execute(sql)

with oracledb.connect(user="svc_quakes", password=OWNER_PW, dsn=DSN) as c, c.cursor() as cur:
    for sql in [
        """create table quakes (
             id varchar2(64) primary key,
             time_ms number(15) not null,
             updated_ms number(15) not null,
             mag binary_double,
             mag_type varchar2(20),
             place varchar2(400),
             lon binary_double not null,
             lat binary_double not null,
             depth_km binary_double not null,
             url varchar2(400) not null)""",
        "create index quakes_time on quakes (time_ms)",
        """create table feed_state (
             id number(1) primary key check (id = 1),
             checked_ms number(15),
             fetched_ms number(15),
             generated_ms number(15),
             last_modified varchar2(64),
             failures number(9) default 0 not null,
             last_error varchar2(400))""",
        "insert into feed_state (id) values (1)",
        """create table places (
             id number generated always as identity primary key,
             owner_uid varchar2(36) not null,
             name varchar2(400 char) not null,
             lat binary_double not null,
             lon binary_double not null,
             radius_km binary_double not null,
             created_at timestamp default sys_extract_utc(systimestamp) not null)""",
        "create index places_owner on places (owner_uid, id)",
        "grant select any table, insert any table, update any table, delete any table on schema svc_quakes to svc_quakes_app",
    ]:
        cur.execute(sql)
    c.commit()
print("setup: svc_quakes and svc_quakes_app, capped at 3")
