"""The keep-alive's sign-in and its retries (ADR 0001, ADR 0010, #90), with a
stand-in connection. Against a real database, with the user the admin
folder makes: tools/migrate/apply-check.sh, on Oracle Free.
  python3 -m unittest discover -s deploy/deployer -p 'test_*.py'
"""

import unittest

import keepalive


class Conn:
    """A stand-in connection whose query returns `row`."""

    def __init__(self, row=(1,)):
        self.row = row
        self.ran = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def cursor(self):
        return self

    def execute(self, sql):
        self.ran.append(sql)

    def fetchone(self):
        return self.row


def connector(*outcomes):
    """Each call takes the next outcome: an exception is raised, a Conn
    returned."""
    calls = []

    def connect():
        calls.append(1)
        o = outcomes[len(calls) - 1]
        if isinstance(o, BaseException):
            raise o
        return o

    return connect, calls


class KeepAlive(unittest.TestCase):
    def run_it(self, *outcomes, attempts=4):
        connect, calls = connector(*outcomes)
        slept, said = [], []
        code = keepalive.keep_alive(connect, sleep=slept.append, attempts=attempts,
                                    waits=(5, 10), say=said.append)
        return code, len(calls), slept, said

    def test_the_query_runs_on_the_first_try(self):
        conn = Conn()
        code, calls, slept, _ = self.run_it(conn)
        self.assertEqual((code, calls, slept), (0, 1, []))
        self.assertEqual(conn.ran, ["select 1 from dual"])

    def test_a_full_database_is_retried_until_it_has_room(self):
        full = Exception("DPY-4011: the database or network closed the connection")
        code, calls, slept, _ = self.run_it(full, full, Conn())
        self.assertEqual((code, calls), (0, 3))
        self.assertEqual(slept, [5, 10])

    def test_its_own_cap_is_retried_too(self):
        capped = Exception("ORA-02391: exceeded simultaneous SESSIONS_PER_USER limit")
        self.assertEqual(self.run_it(capped, Conn())[:2], (0, 2))

    def test_every_attempt_failing_fails_with_the_last_wait_repeated(self):
        down = Exception("DPY-6005: cannot connect to database")
        code, calls, slept, said = self.run_it(down, down, down, down)
        self.assertEqual((code, calls), (1, 4))
        self.assertEqual(slept, [5, 10, 10])
        self.assertIn("no attempt succeeded", said[-1])

    def test_a_wrong_password_is_not_retried(self):
        wrong = Exception("ORA-01017: invalid credential or not authorized; logon denied")
        code, calls, slept, _ = self.run_it(wrong, Conn())
        self.assertEqual((code, calls, slept), (2, 1, []))

    def test_a_locked_or_expired_account_is_not_retried(self):
        for code_ in ("ORA-28000: The account is locked.", "ORA-28001: the password has expired"):
            self.assertEqual(self.run_it(Exception(code_), Conn())[:2], (2, 1))

    def test_a_wrong_answer_is_a_failure(self):
        code, calls, _, _ = self.run_it(Conn(row=None), Conn(row=(2,)), attempts=2)
        self.assertEqual((code, calls), (1, 2))

    def test_the_codes(self):
        self.assertEqual(keepalive.code_of(Exception("x ORA-01017: no")), "ORA-01017")
        self.assertEqual(keepalive.code_of(Exception("DPY-4011: closed")), "DPY-4011")
        self.assertEqual(keepalive.code_of(Exception("no code")), "")


if __name__ == "__main__":
    unittest.main()
