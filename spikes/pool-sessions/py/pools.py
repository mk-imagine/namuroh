"""What a python-oracledb (thin) pool holds, counted from a separate admin
connection in v$session (#193).

  python pools.py setup          the throwaway users and their profile
  python pools.py run NAME...    the named experiments (EXPERIMENTS below)
  python pools.py full           the pool when the whole PDB is full (DPY-4011)
  python pools.py drcp           pooled (DRCP) sessions against the cap

Each line printed is one JSON record. IDLE scales the idle phase (seconds).
"""
import json
import re
import os
import sys
import threading
import time

import oracledb

DSN = os.environ["DB_DSN"]
ADMIN_USER = os.environ.get("ADMIN_USER", "system")
ADMIN_PASSWORD = os.environ["ADMIN_PASSWORD"]
USER = os.environ.get("POOL_USER", "pool_py")
PASSWORD = os.environ.get("POOL_PASSWORD", "Pool_spike_1")
CAP = int(os.environ.get("CAP", "2"))
IDLE = int(os.environ.get("IDLE", "180"))
T0 = time.monotonic()


def log(**rec):
    rec = {"t": round(time.monotonic() - T0, 1), "driver": "python", **rec}
    print(json.dumps(rec), flush=True)


def admin():
    return oracledb.connect(user=ADMIN_USER, password=ADMIN_PASSWORD, dsn=DSN)


class Counter:
    """Counts USER's sessions from its own admin connection; a thread can
    sample it while the load runs."""

    def __init__(self, user=USER):
        self.conn = admin()
        self.user = user.upper()
        self.lock = threading.Lock()

    def count(self):
        with self.lock, self.conn.cursor() as cur:
            cur.execute("select count(*) from v$session where username = :u", u=self.user)
            return cur.fetchone()[0]

    def sample_while(self, fn):
        peak, stop = [0], threading.Event()

        def run():
            while not stop.is_set():
                peak[0] = max(peak[0], self.count())
                time.sleep(0.2)

        th = threading.Thread(target=run)
        th.start()
        try:
            out = fn()
        finally:
            stop.set()
            th.join()
        return peak[0], out


def setup():
    with admin() as conn, conn.cursor() as cur:
        cur.execute("select value from v$parameter where name = 'resource_limit'")
        log(phase="setup", resource_limit=cur.fetchone()[0])
        for stmt in (
            f"create profile pool_cap_{CAP} limit sessions_per_user {CAP} password_life_time unlimited",
            *(f'create user {u} identified by "{PASSWORD}" profile pool_cap_{CAP}' for u in ("pool_py", "pool_node")),
            "grant create session to pool_py, pool_node",
        ):
            try:
                cur.execute(stmt)
            except oracledb.DatabaseError as e:
                log(phase="setup", stmt=stmt.split(" identified")[0], error=str(e).splitlines()[0])


def brief(e):
    """An error's first line and its cause's, without connection IDs."""
    lines = [re.sub(r" ?\(CONNECTION_ID=[^)]*\)", "", ln) for ln in str(e).splitlines() if ln.strip()]
    return " / ".join(ln[:90] for ln in lines[:2])


def load(pool, workers=8, rounds=3, hold=1.0, wait_timeout=None):
    """workers threads, each taking a connection, querying, holding it
    hold s and handing it back, rounds times."""
    ok, errors = [0], {}
    lock = threading.Lock()

    def work():
        for _ in range(rounds):
            try:
                with pool.acquire() as c, c.cursor() as cur:
                    cur.execute("select 1 from dual")
                    cur.fetchone()
                    time.sleep(hold)
                with lock:
                    ok[0] += 1
            except oracledb.Error as e:
                msg = brief(e)
                with lock:
                    errors[msg] = errors.get(msg, 0) + 1

    ths = [threading.Thread(target=work) for _ in range(workers)]
    for th in ths:
        th.start()
    for th in ths:
        th.join()
    return ok[0], errors


def idle(counter, pool, name, seconds=None, again=0):
    """Samples sessions with the pool untouched, then once after a single
    acquire and release (some pools purge idle connections only then), and
    again s after that."""
    seconds = IDLE if seconds is None else seconds
    start = time.monotonic()
    samples = []
    while (el := time.monotonic() - start) <= seconds:
        samples.append((round(el), counter.count(), pool.opened))
        time.sleep(5)
    log(exp=name, phase="idle", samples=samples)
    try:
        with pool.acquire() as c:
            c.ping()
        err = None
    except oracledb.Error as e:
        err = brief(e)
    time.sleep(1)
    log(exp=name, phase="after one acquire", sessions=counter.count(), opened=pool.opened, error=err)
    if again:
        time.sleep(again)
        log(exp=name, phase=f"idle {again} s more", sessions=counter.count(), opened=pool.opened)


EXPERIMENTS = {
    # name: create_pool settings
    "py-default": dict(min=0, max=CAP, increment=1),  # timeout defaults to 0: never
    "py-timeout-60": dict(min=0, max=CAP, increment=1, timeout=60),  # ADR 0010's
    "py-timeout": dict(min=0, max=CAP, increment=1, timeout=20),
    "py-min1": dict(min=1, max=CAP, increment=1, timeout=20),
    "py-over-cap": dict(min=0, max=CAP + 2, increment=1, timeout=20,
                        getmode=oracledb.POOL_GETMODE_TIMEDWAIT, wait_timeout=5000),
    "py-over-cap-wait": dict(min=0, max=CAP + 2, increment=1, timeout=20),  # getmode WAIT, the default
}


def experiment(name):
    kw = EXPERIMENTS[name]
    counter = Counter()
    log(exp=name, settings={k: v for k, v in kw.items()}, before=counter.count())
    pool = oracledb.create_pool(user=USER, password=PASSWORD, dsn=DSN, **kw)
    time.sleep(2)
    log(exp=name, phase="start", sessions=counter.count(), opened=pool.opened)
    t = time.monotonic()
    peak, (ok, errors) = counter.sample_while(lambda: load(pool))
    log(exp=name, phase="load", workers=8, peak=peak, ok=ok, errors=errors,
        seconds=round(time.monotonic() - t, 1), after=counter.count(), opened=pool.opened)
    idle(counter, pool, name, again=min(IDLE, 60))
    pool.close(force=True)
    time.sleep(1)
    log(exp=name, phase="closed", sessions=counter.count())


def full():
    """The whole PDB full: its sessions parameter set a few above those open,
    the rest taken by admin sessions, then the pool under load."""
    counter = Counter()
    cur = counter.conn.cursor()
    cur.execute("select value from v$parameter where name = 'sessions'")
    limit = cur.fetchone()[0]
    cur.execute("select count(*) from v$session where con_id = sys_context('userenv', 'con_id')")
    open_ = cur.fetchone()[0]
    cur.execute(f"alter system set sessions = {open_ + 6} container = current")
    held, err = [], None
    try:
        for _ in range(20):
            try:
                held.append(admin())
            except oracledb.Error as e:
                err = brief(e)
                break
        # hand one back, so the pool can get one session of its two
        held.pop().close()
        time.sleep(1)
        log(exp="py-full", phase="filled", limit=open_ + 6, admin_held=len(held), refused_with=err)
        pool = oracledb.create_pool(user=USER, password=PASSWORD, dsn=DSN, min=0, max=CAP,
                                    increment=1, timeout=20,
                                    getmode=oracledb.POOL_GETMODE_TIMEDWAIT, wait_timeout=5000)
        peak, (ok, errors) = counter.sample_while(lambda: load(pool, workers=4, rounds=2))
        log(exp="py-full", phase="load", peak=peak, ok=ok, errors=errors,
            after=counter.count(), opened=pool.opened)
        for c in held:
            c.close()
        held = []
        time.sleep(1)
        peak, (ok, errors) = counter.sample_while(lambda: load(pool, workers=4, rounds=2))
        log(exp="py-full", phase="load after freeing", peak=peak, ok=ok, errors=errors,
            after=counter.count(), opened=pool.opened)
        idle(counter, pool, "py-full", seconds=45)
        pool.close(force=True)
    finally:
        for c in held:
            c.close()
        cur.execute(f"alter system set sessions = {limit} container = current")


def drcp():
    """Pooled sessions: started from the root as SYS, then the user's pool
    over SERVER=POOLED; v$session and the cap counted as before."""
    root = DSN.replace("FREEPDB1", "FREE")
    with oracledb.connect(user="sys", password=ADMIN_PASSWORD, dsn=root,
                          mode=oracledb.AUTH_MODE_SYSDBA) as sys_, sys_.cursor() as cur:
        try:
            cur.execute("begin dbms_connection_pool.start_pool(); end;")
        except oracledb.DatabaseError as e:
            log(exp="drcp", phase="start_pool", error=str(e).splitlines()[0])
        cur.execute("select connection_pool, status, minsize, maxsize, inactivity_timeout from dba_cpool_info")
        log(exp="drcp", phase="pool", info=cur.fetchall())
    counter = Counter()
    log(exp="drcp", phase="before", sessions=counter.count())
    pooled = DSN.replace("(service_name=FREEPDB1)", "(service_name=FREEPDB1)(server=pooled)")
    pool = oracledb.create_pool(user=USER, password=PASSWORD, dsn=pooled, min=0, max=CAP + 2,
                                increment=1, cclass="SPIKE", purity=oracledb.PURITY_SELF,
                                getmode=oracledb.POOL_GETMODE_TIMEDWAIT, wait_timeout=5000)
    peak, (ok, errors) = counter.sample_while(lambda: load(pool, workers=4, rounds=2))
    log(exp="drcp", phase="load", max=CAP + 2, peak=peak, ok=ok, errors=errors,
        after=counter.count(), opened=pool.opened)
    with counter.conn.cursor() as cur:
        cur.execute("select server, status, count(*) from v$session where username = :u group by server, status",
                    u=USER.upper())
        log(exp="drcp", phase="v$session by server", rows=cur.fetchall())
    idle(counter, pool, "drcp", seconds=30)
    pool.close(force=True)
    # Pooled sessions and the PDB's sessions parameter: fill it with
    # dedicated admin sessions, then sign in over DRCP.
    cur = counter.conn.cursor()
    cur.execute("select value from v$parameter where name = 'sessions'")
    limit = cur.fetchone()[0]
    cur.execute("select count(*) from v$session where con_id = sys_context('userenv', 'con_id')")
    open_ = cur.fetchone()[0]
    cur.execute(f"alter system set sessions = {open_ + 4} container = current")
    held, pooled_conns, res = [], [], []
    try:
        while len(held) < 20:
            try:
                held.append(admin())
            except oracledb.Error as e:
                res.append(("dedicated refused after", len(held), brief(e)))
                break
        for _ in range(CAP):
            try:
                pooled_conns.append(oracledb.connect(user=USER, password=PASSWORD, dsn=pooled,
                                                     cclass="SPIKE", purity=oracledb.PURITY_SELF))
                res.append(("pooled sign-in", "ok"))
            except oracledb.Error as e:
                res.append(("pooled sign-in", brief(e)))
        log(exp="drcp", phase="PDB full of dedicated sessions", limit=open_ + 4, results=res,
            user_sessions=counter.count())
    finally:
        for c in pooled_conns + held:
            c.close()
        cur.execute(f"alter system set sessions = {limit} container = current")


if __name__ == "__main__":
    log(phase="versions", oracledb=oracledb.__version__, python=sys.version.split()[0],
        thin=oracledb.is_thin_mode())
    cmd, *args = sys.argv[1:]
    if cmd == "setup":
        setup()
    elif cmd == "run":
        for name in args or EXPERIMENTS:
            experiment(name)
    elif cmd == "full":
        full()
    elif cmd == "drcp":
        drcp()
