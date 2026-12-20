"""A write as the gateway sends it: POST /picks with its body chunked
(Transfer-Encoding: chunked, no Content-Length), as reqwest's wrap_stream
forwards every write (services/gateway/src/web.rs). Then the same body in
two chunks, and one over the size cap. Prints each status; exits 1 unless
they are 201, 201 and 400.

  python -P /measure/chunked.py BASE_URL"""

import http.client
import json
import sys
from urllib.parse import urlsplit

sys.path.insert(0, "/measure")
from load import token  # noqa: E402


def post(target, chunks) -> int:
    conn = http.client.HTTPConnection(target.hostname, target.port, timeout=10)
    conn.request("POST", "/picks", body=iter(chunks), encode_chunked=True,
                 headers={"Authorization": "Bearer " + token(), "Content-Type": "application/json"})
    r = conn.getresponse()
    r.read()
    return r.status


def main():
    target = urlsplit(sys.argv[1])
    body = json.dumps({"game_id": "game-a", "label": "chunked", "quantity": 2, "amount": 3}).encode()
    got = [post(target, [body]), post(target, [body[:10], body[10:]]),
           post(target, [b'{"label": "' + b"a" * 70000 + b'"}'])]
    print("one chunk", got[0], "; two chunks", got[1], "; over the cap", got[2])
    sys.exit(0 if got == [201, 201, 400] else 1)


if __name__ == "__main__":
    main()
