"""namuroh: what every Python service shares (ADR 0008), so each rule is
written once per language, not once per service:

  check        requests checked against the contract at runtime (rule 7)
  web          the error shape, the refusals, a body's size cap
  config       settings from the environment, a secret from its file
  db           a connection pool's settings and its retry (ADR 0010)
  log          one JSON object a line on stdout, the libraries' lines too
  liveness, healthcheck   the container's own probe, on its loopback
  loop         a warning when the event loop is blocked

It lives in the lottery's folder until a second service needs it, then in
libs/python/ (ADR 0012). ADR 0007's token check joins it in the lottery's
slice 4, the first slice that checks a token.
"""
