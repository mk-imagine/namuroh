#!/usr/bin/env bash
# Writes S5's .env and .env.cloud for the cloud half, on namurim, from S1's
# and S2's .env.cloud there. Prints key names only, never values.
# The passwords that must match the cloud come from those files: S1's for
# svc_go_app, S2's for svc_keycloak_app and the sign-in check. The rest are
# new, for the local target only.
set -euo pipefail
cd "$(dirname "$0")"
[ -e .env ] || [ -e .env.cloud ] && { echo "refusing to overwrite .env or .env.cloud" >&2; exit 1; }
python3 - <<'PY'
import os, secrets
def read(p):
    return dict(l.rstrip("\n").split("=", 1) for l in open(p) if "=" in l and not l.startswith("#"))
s1, s2 = read("../s1/.env.cloud"), read("../s2/.env.cloud")
new = lambda: "Pw" + secrets.token_hex(12)
env = {k: new() for k in ("ADMIN_PASSWORD", "SVC_GO_PASSWORD", "SVC_RUST_PASSWORD", "SVC_RUST_APP_PASSWORD",
                          "KEEPALIVE_PASSWORD", "SVC_KEYCLOAK_PASSWORD", "DB_BACKUP_PASSWORD", "KC_ADMIN_PASSWORD",
                          "S3_TEST_PASSWORD", "S3_STANDIN_PASSWORD", "S3_GATEWAY_SECRET", "S3_CHECK_SECRET",
                          "S3_BROKER_SECRET", "DUMP_PASSWORD")}
env["SVC_GO_APP_PASSWORD"] = s1["SVC_GO_APP_PASSWORD"]
env["SVC_KEYCLOAK_APP_PASSWORD"] = s2["SVC_KEYCLOAK_APP_PASSWORD"]
cloud = {"CLOUD_ADMIN_USER": s1["ADMIN_USER"], "CLOUD_ADMIN_PASSWORD": s1["ADMIN_PASSWORD"],
         "CLOUD_DSN": s1["DB_DSN"], "CLOUD_DATA_TS": s1["DATA_TS"], "CLOUD_DB_BACKUP_PASSWORD": new(),
         "S2_CHECK_SECRET": s2["S2_CHECK_SECRET"], "S2_TEST_PASSWORD": s2["S2_TEST_PASSWORD"]}
for name, d in ((".env", env), (".env.cloud", cloud)):
    fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.writelines(f"{k}={v}\n" for k, v in d.items())
    print(name, "keys:", " ".join(d))
PY
