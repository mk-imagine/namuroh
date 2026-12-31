"""A container's health check: `python -P -m namuroh.healthcheck` asks the
loopback probe (liveness.py), exit 0 on 200. Each check starts an
interpreter, so it imports only socket, not urllib.request, whose imports
(http.client, email, ssl) took most of each run in the Python service spike.
It reads the answer to its end, so the probe never writes to a closed
socket."""

import socket
import sys


def main(address: tuple[str, int] = ("127.0.0.1", 8081)) -> int:
    try:
        with socket.create_connection(address, timeout=2) as s:
            s.sendall(b"GET / HTTP/1.0\r\nHost: localhost\r\n\r\n")
            answer = b""
            while chunk := s.recv(256):
                answer += chunk
    except OSError:
        return 1
    return 0 if answer.split(b" ", 2)[1:2] == [b"200"] else 1


if __name__ == "__main__":
    sys.exit(main())
