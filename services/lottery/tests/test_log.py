"""One log format (namuroh.log), whatever writes the line."""

import json
import subprocess
import sys
import textwrap
from typing import Any


def run(code: str) -> tuple[int, list[dict[str, Any]], str]:
    """Runs a script of its own, since take_over changes the whole process."""
    done = subprocess.run([sys.executable, "-P", "-W", "always", "-c", textwrap.dedent(code)],
                          capture_output=True, text=True, timeout=30, check=False)
    return done.returncode, [json.loads(line) for line in done.stdout.splitlines()], done.stderr


def test_the_libraries_lines_are_the_services() -> None:
    code, lines, err = run("""
        import logging, warnings
        from namuroh import log
        log.take_over()
        logging.getLogger("uvicorn.error").info("started %d", 5)
        logging.getLogger("asyncio").debug("not shown")
        logging.getLogger("other").warning("one %s", "two", "three")
        try:
            raise ValueError("SECRET")
        except ValueError:
            logging.getLogger("uvicorn.error").exception("failed")
        warnings.warn("old")
        log.info("ours", count=3)
    """)
    assert (code, err) == (0, "")
    assert [(x["level"], x["msg"].split("\n")[0]) for x in lines[:3]] == [
        ("INFO", "started 5"), ("WARN", "one %s"), ("ERROR", "failed")]
    assert lines[2]["error"] == "ValueError" and lines[2]["logger"] == "uvicorn.error"
    assert lines[3]["logger"] == "py.warnings"
    assert lines[4]["count"] == 3
    assert all(x["time"].endswith("Z") for x in lines)
    assert "SECRET" not in json.dumps(lines)


def test_an_uncaught_exception_is_a_line() -> None:
    code, lines, err = run("""
        import threading
        from namuroh import log
        log.take_over()
        def fail():
            raise ValueError("SECRET")
        t = threading.Thread(target=fail)
        t.start()
        t.join()
        class Dies:
            def __del__(self):
                fail()
        Dies()
        fail()
    """)
    assert (code, err) == (1, "")
    assert [x["msg"] for x in lines] == [
        "uncaught in a thread", "uncaught where nothing can catch it", "uncaught"]
    assert "SECRET" not in json.dumps(lines)


def test_a_task_no_one_awaits_is_a_line() -> None:
    code, lines, err = run("""
        import asyncio, gc
        from namuroh import log
        log.take_over()
        async def fail():
            raise ValueError("SECRET")
        async def main():
            asyncio.get_running_loop().set_exception_handler(log.loop_failed)
            task = asyncio.create_task(fail())
            await asyncio.sleep(0)
            del task
            gc.collect()
            await asyncio.sleep(0)
        asyncio.run(main())
    """)
    assert (code, err) == (0, "")
    assert [(x["logger"], x["error"]) for x in lines] == [("asyncio", "ValueError")]
    assert "SECRET" not in json.dumps(lines)


def test_a_blocked_loop_is_a_line() -> None:
    code, lines, err = run("""
        import asyncio, time
        from namuroh import log, loop
        async def main():
            watching = asyncio.create_task(loop.watch())
            await asyncio.sleep(0.2)
            time.sleep(0.8)
            await asyncio.sleep(0.2)
            watching.cancel()
        asyncio.run(main())
    """)
    assert (code, err) == (0, "")
    assert [x["msg"] for x in lines] == ["event loop late"]
