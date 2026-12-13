# libs

A shared helper package per language, in `libs/<language>/`: decoding that refuses `null`, the token check and the error shape (ADR 0008). Added once a second service in that language needs it; until then the package lives in that language's one service. Go's is `services/whoami/internal/platform`. Layout: ADR 0012.
