"""Compose's health check: `python -P -m pyspike.healthcheck` asks the
loopback probe (liveness.py), exit 0 on 200. It runs every 2 s, so it
imports only socket, not urllib.request, whose imports (http.client, email,
ssl) took most of each run (README, "Health check"). It reads the answer
to its end, so the probe never writes to a closed socket."""

import socket
import sys

try:
    with socket.create_connection(("127.0.0.1", 8081), timeout=2) as s:
        s.sendall(b"GET / HTTP/1.0\r\nHost: localhost\r\n\r\n")
        answer = b""
        while chunk := s.recv(256):
            answer += chunk
    sys.exit(0 if answer.split(b" ", 2)[1:2] == [b"200"] else 1)
except OSError:
    sys.exit(1)
