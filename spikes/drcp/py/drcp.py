"""DRCP on Always Free: what it counts against the 30 sessions, how it behaves when full, what it costs."""
import argparse
import os
import re
import statistics
import threading
import time

import oracledb

DSN = os.environ["DB_DSN"]
BOUNDARY = f"(POOL_BOUNDARY={os.environ['DRCP_BOUNDARY']})" if os.environ.get("DRCP_BOUNDARY") else ""
POOLED, n = re.subn(r"\(\s*connect_data\s*=", "(CONNECT_DATA=(SERVER=POOLED)" + BOUNDARY, DSN, count=1, flags=re.I)
assert n == 1, "DB_DSN has no CONNECT_DATA"
ADMIN = dict(user=os.environ.get("ADMIN_USER", "admin"), password=os.environ["ADMIN_PASSWORD"])
APP = dict(user="svc_go_app", password=os.environ["SVC_GO_APP_PASSWORD"])
DRCP = dict(cclass="NAMUROH_DRCP", purity=oracledb.PURITY_SELF)
COUNT = """select nvl(username, '-'), server, count(*) from v$session where type = 'USER'
           group by nvl(username, '-'), server order by 1, 2"""


def admin() -> oracledb.Connection:
    return oracledb.connect(dsn=DSN, **ADMIN)


def counts(cur) -> list:
    cur.execute(COUNT)
    return cur.fetchall()


def fmt(c: list) -> str:
    return f"{sum(n for *_, n in c)} user sessions: " + ", ".join(f"{u}/{s} {n}" for u, s, n in c)


def err(e: Exception) -> str:
    return str(e).splitlines()[0]


def cmd_info(a) -> None:
    with admin() as conn:
        cur = conn.cursor()
        for q in ("select connection_pool, status, minsize, maxsize, incrsize, inactivity_timeout, max_think_time, "
                  "max_use_session, max_lifetime_session, num_cbrok, maxconn_cbrok from dba_cpool_info",
                  "select name, value from v$parameter where name in ('sessions', 'processes') order by 1",
                  "select * from v$cpool_stats"):
            try:
                cur.execute(q)
                cols = [d[0].lower() for d in cur.description]
                rows = cur.fetchall()
                print(f"INFO {q.split()[-1] if 'where' not in q else 'v$parameter'}: " + ("; ".join(str(dict(zip(cols, r))) for r in rows) or "no rows"))
            except oracledb.DatabaseError as e:
                print(f"INFO {q.split(' from ')[1].split()[0]}: {err(e)}")
        print(f"INFO now: {fmt(counts(cur))}")
        t = time.perf_counter()
        p = oracledb.connect(dsn=POOLED, **APP, **DRCP)
        pc = p.cursor()
        pc.execute("select user from dual")
        print(f"INFO a pooled connection as {pc.fetchone()[0]}: connect and query in {(time.perf_counter() - t) * 1000:.0f} ms")
        print(f"INFO with it open: {fmt(counts(cur))}")
        p.close()
        time.sleep(1)
        print(f"INFO after it closed: {fmt(counts(cur))}")


def cmd_burst(a) -> None:
    mon = admin()
    mcur = mon.cursor()
    print(f"INFO before: {fmt(counts(mcur))}")
    t0 = time.perf_counter()
    pool = oracledb.create_pool(dsn=POOLED, min=a.clients, max=a.clients, increment=1, **APP, **DRCP)
    print(f"INFO a client pool of {a.clients} connections opened in {time.perf_counter() - t0:.1f} s")
    time.sleep(2)
    print(f"INFO the pool idle: {fmt(counts(mcur))}")
    results, peak, stop, dedicated = [None] * a.clients, [[]], threading.Event(), [None]

    def sampler() -> None:
        while not stop.is_set():
            c = counts(mcur)
            if sum(n for *_, n in c) > sum(n for *_, n in peak[0]):
                peak[0] = c
            time.sleep(0.2)

    def worker(i: int) -> None:
        t = time.perf_counter()
        try:
            with pool.acquire() as c:
                c.cursor().execute("begin dbms_session.sleep(:s); end;", s=a.hold)
            results[i] = ("ok", time.perf_counter() - t)
        except Exception as e:
            results[i] = (err(e), time.perf_counter() - t)

    s = threading.Thread(target=sampler)
    s.start()
    threads = [threading.Thread(target=worker, args=(i,)) for i in range(a.clients)]
    t0 = time.perf_counter()
    for t in threads:
        t.start()
    time.sleep(a.hold / 2)
    t = time.perf_counter()
    try:
        admin().close()
        dedicated[0] = f"connected in {(time.perf_counter() - t) * 1000:.0f} ms"
    except Exception as e:
        dedicated[0] = err(e)
    for t in threads:
        t.join()
    took = time.perf_counter() - t0
    stop.set()
    s.join()
    ok = sorted(d for r, d in results if r == "ok")
    errors = {}
    for r, _ in results:
        if r != "ok":
            errors[r] = errors.get(r, 0) + 1
    print(f"INFO burst: {a.clients} requests at once, each holding a session {a.hold} s; all done in {took:.1f} s")
    if ok:
        print(f"INFO   {len(ok)} succeeded; time per request min {ok[0]:.1f} s, median {statistics.median(ok):.1f} s, max {ok[-1]:.1f} s")
    for r, k in errors.items():
        print(f"INFO   {k} failed: {r}")
    print(f"INFO   peak: {fmt(peak[0])}")
    print(f"INFO   a dedicated ADMIN sign-in during the burst: {dedicated[0]}")
    pool.close()
    time.sleep(2)
    print(f"INFO after: {fmt(counts(mcur))}")
    mon.close()


def cmd_latency(a) -> None:
    def run(name, f) -> None:
        ts = []
        for _ in range(a.n):
            t = time.perf_counter()
            f()
            ts.append((time.perf_counter() - t) * 1000)
        ts.sort()
        print(f"INFO {name}: median {statistics.median(ts):.1f} ms, p90 {ts[int(len(ts) * 0.9) - 1]:.1f} ms")

    def q(c) -> None:
        c.cursor().execute("select 1 from dual").fetchall()

    def new_dedicated() -> None:
        with oracledb.connect(dsn=DSN, **APP) as c:
            q(c)

    def new_pooled() -> None:
        with oracledb.connect(dsn=POOLED, **APP, **DRCP) as c:
            q(c)

    held = oracledb.connect(dsn=DSN, **APP)
    dpool = oracledb.create_pool(dsn=POOLED, min=1, max=1, increment=1, **APP, **DRCP)

    def from_drcp_pool() -> None:
        with dpool.acquire() as c:
            q(c)

    run("a query on a held dedicated connection (the round trip)", lambda: q(held))
    run("a query from a client pool over DRCP (acquire, query, release)", from_drcp_pool)
    run("a new dedicated connection per request", new_dedicated)
    run("a new DRCP connection per request", new_pooled)
    held.close()
    dpool.close()


def safe_counts() -> str:
    try:
        with admin() as c:
            return fmt(counts(c.cursor()))
    except oracledb.DatabaseError as x:
        return f"(a new monitor couldn't connect: {err(x)})"


def cmd_fill(a) -> None:
    """Opens dedicated sessions until one is refused, then checks which earlier sessions survived."""
    mon = admin()
    mcur = mon.cursor()
    print(f"INFO before: {fmt(counts(mcur))}")
    try:
        mcur.execute("select sessions_max, sessions_current, sessions_highwater from v$license")
        print(f"INFO v$license: {mcur.fetchone()}")
    except oracledb.DatabaseError as x:
        print(f"INFO v$license: {err(x)}")
    held, e = [], None
    while len(held) < 60:
        try:
            held.append(admin())
        except oracledb.DatabaseError as x:
            e = err(x)
            break
    print(f"INFO opened {len(held)} more dedicated sessions, then: {e or 'no refusal by 60'}")
    alive = 0
    for c in [mon] + held:
        try:
            c.cursor().execute("select 1 from dual").fetchall()
            alive += 1
        except oracledb.DatabaseError:
            pass
    print(f"INFO of the {len(held) + 1} dedicated sessions this run opened, {alive} still answer")
    print(f"INFO now: {safe_counts()}")
    for c in [mon] + held:
        try:
            c.close()
        except oracledb.DatabaseError:
            pass
    time.sleep(2)
    print(f"INFO after closing them: {safe_counts()}")


def cmd_count(a) -> None:
    print(f"INFO {safe_counts()}")


def cmd_hold_then_burst(a) -> None:
    """Holds dedicated sessions first, then runs a DRCP burst beside them."""
    held = [admin() for _ in range(a.dedicated)]
    print(f"INFO holding {len(held)} dedicated sessions: {safe_counts()}")
    cmd_burst(a)
    alive = 0
    for c in held:
        try:
            c.cursor().execute("select 1 from dual").fetchall()
            alive += 1
        except oracledb.DatabaseError:
            pass
        try:
            c.close()
        except oracledb.DatabaseError:
            pass
    print(f"INFO of the {len(held)} held dedicated sessions, {alive} still answered after the burst")

POOL_INFO = ("select minsize, maxsize, incrsize, inactivity_timeout, max_think_time, max_use_session, "
             "max_lifetime_session from dba_cpool_info where connection_pool = 'SYS_DEFAULT_CONNECTION_POOL'")


def cmd_configure(a) -> None:
    """Tries to change the pool's maxsize and inactivity timeout as ADMIN; prints the before and after."""
    with admin() as c:
        cur = c.cursor()
        cur.execute(POOL_INFO)
        print(f"INFO pool now: {cur.fetchone()}")
        for name, value in a.set:
            try:
                cur.execute("begin dbms_connection_pool.alter_param('', :n, :v); end;", n=name, v=value)
                print(f"INFO alter_param {name}={value}: accepted")
            except oracledb.DatabaseError as x:
                print(f"INFO alter_param {name}={value}: {err(x)}")
        cur.execute(POOL_INFO)
        print(f"INFO pool after: {cur.fetchone()}")


def busy_pool(n: int, hold: float, user: dict = APP):
    """Starts n requests at once over DRCP, each holding a session for `hold` seconds. Returns (threads, results)."""
    pool = oracledb.create_pool(dsn=POOLED, min=n, max=n, increment=1, **user, **DRCP)
    results = [None] * n

    def worker(i: int) -> None:
        t = time.perf_counter()
        try:
            with pool.acquire() as c:
                c.cursor().execute("begin dbms_session.sleep(:s); end;", s=hold)
            results[i] = ("ok", time.perf_counter() - t)
        except Exception as e:
            results[i] = (err(e), time.perf_counter() - t)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    return pool, threads, results


def summary(results: list) -> str:
    ok = sorted(d for r, d in results if r == "ok")
    out = f"{len(ok)} succeeded" + (f" (time each {ok[0]:.1f}-{ok[-1]:.1f} s)" if ok else "")
    errors = {}
    for r, _ in results:
        if r != "ok":
            errors[r] = errors.get(r, 0) + 1
    return out + "".join(f"; {k} failed: {r}" for r, k in errors.items())


def cmd_profile_pooled(a) -> None:
    """Caps svc_go_app at 2 sessions with a profile, then sends 5 DRCP requests at once as it."""
    mon = admin()
    cur = mon.cursor()
    cur.execute("select profile from dba_users where username = 'SVC_GO_APP'")
    before = cur.fetchone()[0]
    try:
        cur.execute("create profile s6_two limit sessions_per_user 2")
        cur.execute("alter user svc_go_app profile s6_two")
        print(f"INFO svc_go_app capped at 2 by a profile; now: {fmt(counts(cur))}")
        pool, threads, results = busy_pool(5, 3)
        peak = []
        while any(t.is_alive() for t in threads):
            c = counts(cur)
            if sum(n for *_, n in c) > sum(n for *_, n in peak):
                peak = c
            time.sleep(0.2)
        print(f"INFO 5 DRCP requests at once, holding 3 s each: {summary(results)}")
        print(f"INFO   peak: {fmt(peak)}")
        pool.close()
    finally:
        cur.execute(f"alter user svc_go_app profile {before}")
        cur.execute("begin execute immediate 'drop profile s6_two cascade'; exception when others then null; end;")
        cur.execute("select profile from dba_users where username = 'SVC_GO_APP'")
        print(f"INFO svc_go_app's profile back to {cur.fetchone()[0]}")
        mon.close()


def cmd_split(a) -> None:
    """Keeps `pooled` DRCP sessions busy, then opens dedicated sessions until one is refused."""
    print(f"INFO before: {safe_counts()}")
    pool, threads, results = busy_pool(a.pooled, a.hold)
    time.sleep(5)
    print(f"INFO {a.pooled} DRCP requests running: {safe_counts()}")
    held, e = [], None
    while len(held) < 35:
        try:
            held.append(admin())
        except oracledb.DatabaseError as x:
            e = err(x)
            break
    alive = 0
    for c in held:
        try:
            c.cursor().execute("select 1 from dual").fetchall()
            alive += 1
        except oracledb.DatabaseError:
            pass
    print(f"INFO beside them, {len(held)} dedicated sessions opened, then: {e or 'no refusal by 35'}; {alive} still answer")
    for c in held:
        try:
            c.close()
        except oracledb.DatabaseError:
            pass
    for t in threads:
        t.join()
    print(f"INFO the {a.pooled} DRCP requests: {summary(results)}")
    pool.close()
    time.sleep(2)
    print(f"INFO after: {safe_counts()}")


USERS = ["S6_PY", "S6_PYB", "S6_GO", "S6_RUST", "S6_NODE", "S6_NODEB"]
TEST = lambda: dict(user=os.environ["DRCP_USER"], password=os.environ["DRCP_PASSWORD"])


def cmd_setup(a) -> None:
    """Throwaway users, one per driver, each capped at 2 sessions by a profile."""
    with admin() as c:
        cur = c.cursor()
        cur.execute("create profile s6_cap2 limit sessions_per_user 2")
        for u in USERS:
            cur.execute(f'create user {u} identified by "{os.environ["DRCP_PASSWORD"]}" profile s6_cap2')
            cur.execute(f"grant create session to {u}")
        print(f"INFO created {', '.join(USERS)}, each capped at 2 sessions")


def cmd_teardown(a) -> None:
    with admin() as c:
        cur = c.cursor()
        for u in USERS:
            for attempt in range(12):
                cur.execute("select sid, serial# from v$session where username = :u", u=u)
                for sid, serial in cur.fetchall():
                    try:
                        cur.execute(f"alter system kill session '{sid},{serial}' immediate")
                    except oracledb.DatabaseError as x:
                        print(f"INFO kill {u} session: {err(x)}")
                try:
                    cur.execute(f"drop user {u} cascade")
                    break
                except oracledb.DatabaseError as x:
                    if attempt == 11:
                        print(f"INFO drop {u}: {err(x)}")
                    time.sleep(5)
        cur.execute("begin execute immediate 'drop profile s6_cap2 cascade'; exception when others then null; end;")
        cur.execute("select count(*) from dba_users where username like 'S6\\_%' escape '\\'")
        print(f"INFO test users left: {cur.fetchone()[0]}")


def cmd_idle_pool(a) -> None:
    """python-oracledb as a driver under test, like the Go, Rust and Node programs."""
    pool = oracledb.create_pool(dsn=POOLED, min=0, max=2, increment=1, **TEST(), **DRCP)
    def burst() -> None:
        with pool.acquire() as c:
            c.cursor().execute("begin dbms_session.sleep(1); end;")
    ts = [threading.Thread(target=burst) for _ in range(2)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    lat = []
    for _ in range(30):
        t = time.perf_counter()
        with pool.acquire() as c:
            c.cursor().execute("select 1 from dual").fetchall()
        lat.append((time.perf_counter() - t) * 1000)
    print(f"python-oracledb {oracledb.__version__}: median {statistics.median(lat):.1f} ms over 30 requests (acquire, query, release)")
    print("IDLE", flush=True)
    time.sleep(30)
    t = time.perf_counter()
    try:
        with pool.acquire() as c:
            c.cursor().execute("select 1 from dual").fetchall()
        print(f"after idle: a request succeeded in {(time.perf_counter() - t) * 1000:.1f} ms")
    except oracledb.DatabaseError as x:
        print(f"after idle: error: {err(x)}")
    pool.close()


def cmd_requests(a) -> None:
    """A second client: a requests at once as the same user, same connection class, each holding --hold s."""
    pool, threads, results = busy_pool(a.n, a.hold, TEST())
    [t.join() for t in threads]
    print(f"cross-check, {a.n} more requests as the same user while the driver idles: {summary(results)}")
    pool.close()


def cmd_who(a) -> None:
    """The test users' sessions: kind, status and the client program that opened each."""
    with admin() as c:
        cur = c.cursor()
        cur.execute("""select username, server, status, nvl(program, '-'), count(*) from v$session
                       where username like 'S6%' group by username, server, status, nvl(program, '-') order by 1, 2, 3""")
        rows = cur.fetchall()
        print(f"  {a.label}: " + ("; ".join(f"{u} {s} {st} {p[:30]} x{n}" for u, s, st, p, n in rows) or "no test-user sessions"))


def main() -> None:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(required=True)
    s = sub.add_parser("info"); s.set_defaults(f=cmd_info)
    s = sub.add_parser("burst"); s.add_argument("clients", type=int); s.add_argument("--hold", type=float, default=3); s.set_defaults(f=cmd_burst)
    s = sub.add_parser("latency"); s.add_argument("--n", type=int, default=30); s.set_defaults(f=cmd_latency)
    s = sub.add_parser("fill"); s.set_defaults(f=cmd_fill)
    s = sub.add_parser("count"); s.set_defaults(f=cmd_count)
    s = sub.add_parser("setup"); s.set_defaults(f=cmd_setup)
    s = sub.add_parser("who"); s.add_argument("label"); s.set_defaults(f=cmd_who)
    s = sub.add_parser("teardown"); s.set_defaults(f=cmd_teardown)
    s = sub.add_parser("idle-pool"); s.set_defaults(f=cmd_idle_pool)
    s = sub.add_parser("requests"); s.add_argument("n", type=int); s.add_argument("--hold", type=float, default=2); s.set_defaults(f=cmd_requests)
    s = sub.add_parser("profile-pooled"); s.set_defaults(f=cmd_profile_pooled)
    s = sub.add_parser("split"); s.add_argument("pooled", type=int); s.add_argument("--hold", type=float, default=40); s.set_defaults(f=cmd_split)
    s = sub.add_parser("configure"); s.add_argument("--set", nargs=2, action="append", default=[]); s.set_defaults(f=cmd_configure)
    s = sub.add_parser("hold-then-burst"); s.add_argument("dedicated", type=int); s.add_argument("clients", type=int); s.add_argument("--hold", type=float, default=3); s.set_defaults(f=cmd_hold_then_burst)
    a = p.parse_args()
    a.f(a)


if __name__ == "__main__":
    main()
