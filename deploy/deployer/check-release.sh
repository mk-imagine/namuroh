#!/bin/sh
# Production's compose file (deploy/release/compose.yaml) passes the
# deployer's allowlist (#92): rendered in the same sandbox the deployer uses,
# with a made-up digest for each image in tools/release/images.json and
# made-up settings, then checked by plan.py; and every secret it names is one
# the VM's policy allows (infra/vault.tf, vm_secret_names), NAME.version
# being NAME's version number (#169). Then each service, in it and in the
# local stack's compose file, rendered the same way, is locked down, the
# two files alike (hardening.py, #251), and each service in production's
# takes only its own runtime secret. Prints the plan: the secrets Vault must
# hold, by name, and the order services start in. Needs Docker.
set -eu
cd "$(dirname "$0")"
HERE="$(pwd)"
ROOT="$(cd ../.. && pwd)"
DOCKER_CLI_IMAGE="$(sed -n 's/^DOCKER_CLI_IMAGE="\(.*\)"$/\1/p' deployer.sh)"
WORK="$(mktemp -d)"
# shellcheck disable=SC2064 # expand now: the folder to remove is this one
trap "rm -rf '${WORK:?}'" EXIT
REGISTRY=ghcr.io/mk-imagine
python3 -I - "$ROOT/tools/release/images.json" "$REGISTRY" "$WORK" <<'PY'
import hashlib, json, sys
names = [i["name"] for i in json.load(open(sys.argv[1]))]
images = {n: f"{sys.argv[2]}/namuroh-{n}@sha256:{hashlib.sha256(n.encode()).hexdigest()}" for n in names}
json.dump({"commit": "0" * 40, "images": images}, open(f"{sys.argv[3]}/release.json", "w"))
with open(f"{sys.argv[3]}/env", "w") as f:
    for n, ref in images.items():
        f.write(f"IMAGE_{n.upper().replace('-', '_')}={ref}\n")
    f.write("SITE_HOST=namuroh.com\nAUTH_HOST=auth.namuroh.com\nSECRETS_DIR=/run/namuroh/secrets\n")
    f.write("BACKUP_BUCKET_URI=https://objectstorage.us-sanjose-1.oraclecloud.com/n/example/b/namuroh-backups/o/\n")
    f.write("DB_DSN=(description=(address=(protocol=tcps)(port=1521)(host=adb.example.oraclecloud.com))"
            "(connect_data=(service_name=x_namuroh_tp.adb.oraclecloud.com))(security=(ssl_server_dn_match=yes)))\n")
PY
docker run --rm --network none -v "$ROOT/deploy/release:/r:ro" -w /r --env-file "$WORK/env" "$DOCKER_CLI_IMAGE" \
  docker compose -p namuroh -f compose.yaml --profile '*' config --format json > "$WORK/resolved.json"
python3 -I "$HERE/plan.py" check "$WORK/resolved.json" "$WORK/release.json" /run/namuroh/secrets > "$WORK/plan.json"
# The local stack's file alone, with made-up values for what it requires.
docker run --rm --network none -v "$ROOT/compose.yaml:/r/compose.yaml:ro" -w /r \
  -e SECRETS_DIR=/run/secrets -e ORACLE_PASSWORD=made-up "$DOCKER_CLI_IMAGE" \
  docker compose -p namuroh -f compose.yaml --profile '*' config --format json > "$WORK/local.json"
python3 -I "$HERE/hardening.py" "$WORK/resolved.json" "$WORK/local.json"
python3 -I -c 'import json, re, sys
p = json.load(open(sys.argv[1]))
tf = open(sys.argv[2]).read()
block = re.search(r"\bvm_secret_names = \[(.*?)\]", tf, re.S).group(1)
allowed = set(re.findall(r"^\s*\"([^\"]+)\",", block, re.M))
missing = sorted({s.removesuffix(".version") for s in p["secrets"]} - allowed)
if missing:
    sys.exit("check-release.sh: Vault'"'"'s policy (infra/vault.tf, vm_secret_names) doesn'"'"'t name " + ", ".join(missing))
print("check-release.sh: production'"'"'s compose file passes the allowlist, every service is locked down and takes only its own runtime secret, and Vault'"'"'s policy names its secrets")
print("  secrets Vault must hold:", " ".join(s for s in p["secrets"] if not s.endswith(".version")))
print("  with their version numbers:", " ".join(s for s in p["secrets"] if s.endswith(".version")) or "none")
print("  deploy steps:", " ".join(p["steps"]))
print("  services, in order:", " ".join(p["services"]))' "$WORK/plan.json" "$ROOT/infra/vault.tf"
