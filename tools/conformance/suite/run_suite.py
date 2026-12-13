"""Waits for the service under test to listen, then runs the suite. Extra
arguments go to pytest."""

import os
import socket
import sys
import time
from urllib.parse import urlparse

import pytest

url = urlparse(os.environ["TARGET_URL"])
deadline = time.monotonic() + 60
while True:
    try:
        socket.create_connection((url.hostname, url.port or 80), timeout=2).close()
        break
    except OSError:
        if time.monotonic() > deadline:
            sys.exit(f"conformance: {os.environ['TARGET_URL']} didn't start listening within 60 s")
        time.sleep(0.5)
sys.exit(pytest.main(["-p", "no:cacheprovider", "-q", "--tb=short", "-rf", "/suite", *sys.argv[1:]]))
