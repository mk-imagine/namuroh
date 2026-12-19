"""A static server that sends the site's CSP (ADR 0018) on every answer,
to check the stylesheets need nothing it forbids. Run in Docker:
  docker run --rm -d --name site-look-csp -p 127.0.0.1:18226:8000 \\
    -v $PWD:/srv:ro python:3.12-slim python /srv/tools/serve.py"""
import functools
import http.server


class Handler(http.server.SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header("Content-Security-Policy", "default-src 'self'")
        self.send_header("Cache-Control", "no-store")
        super().end_headers()


http.server.ThreadingHTTPServer(("0.0.0.0", 8000), functools.partial(Handler, directory="/srv")).serve_forever()
