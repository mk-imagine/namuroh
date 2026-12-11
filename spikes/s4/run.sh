#!/usr/bin/env bash
# S4, the whole run, in Docker: validate the contract, check the generated
# code, exchange requests, test compatible and breaking changes. Results go
# to out/results.txt.
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p out/contracts
docker compose --profile callers down --remove-orphans >/dev/null 2>&1 || true
docker rm -f s4-strict-svc >/dev/null 2>&1 || true

callers() {  # run each caller once; prints its PASS/FAIL/INFO lines
  for c in rust ts py; do docker compose run --rm "caller-$c" 2>&1 | grep -E '^(PASS|FAIL|INFO)' || true; done
}

{
echo "== 1. The contract files are valid"
docker build -q --target tools -t s4-py-tools py >/dev/null
docker run --rm -v "$PWD/contract:/contract:ro" s4-py-tools sh -c 'openapi-spec-validator /contract/openapi.yaml && python -c "
import json, jsonschema
s = json.load(open(\"/contract/contract.json\"))
jsonschema.Draft202012Validator.check_schema(s)
print(\"/contract/contract.json: valid JSON Schema 2020-12,\", len(s[\"\$defs\"]), \"types\")"'

echo
echo "== 2. What the generated code needs at runtime"
python3 - <<'PY'
import re
go = re.findall(r'^import "([^"]+)"', open("go/contract/contract.go").read(), re.M)
rs = sorted(set(re.findall(r'::\s*([a-z_]+)\s*::', open("rust/src/contract.rs").read())) - {"error"})
ts = re.findall(r'^import .*', open("ts/gen/contract.ts").read(), re.M)
py = sorted({m.split()[1].split(".")[0] for m in re.findall(r'^(?:from|import) \S+', open("py/contract.py").read(), re.M)})
print(f"go:   {', '.join(go)} (all standard library)")
print(f"rust: {', '.join(rs)}")
print(f"ts:   {len(ts)} imports (types only, erased at runtime)")
print(f"py:   {', '.join(py)}")
PY

echo
echo "== 3. The committed generated code matches the contract (step 5; generated fresh)"
./check-generated.sh
python3 mutate.py optional-field out/contracts/optional-field
echo "-- after adding an optional field to the contract, without regenerating:"
if ./check-generated.sh out/contracts/optional-field; then echo "FAIL: the check missed it"; else echo "PASS: the check fails"; fi

echo
echo "== 4. Build (types generated at build time) and exchange (step 3)"
docker compose --profile callers build >/dev/null 2>&1
docker compose up -d --wait svc-go >/dev/null 2>&1
callers
docker compose run --rm caller-py >/dev/null 2>&1 || true
docker compose logs svc-go --no-log-prefix 2>&1 | grep -E 'heartbeat from ""' | sed 's/^/INFO go logged, for the null body: /' | head -1

echo
echo "== 5. A newer service adds a field these callers don't know (open schemas)"
EXTRA_FIELD=1 docker compose up -d --wait --force-recreate svc-go >/dev/null 2>&1
callers | grep -E 'Manifest'

echo
echo "== 6. The same, with closed schemas (additionalProperties: false)"
python3 mutate.py strict out/contracts/strict
for l in go rust ts py; do
  if [ "$l" = go ]; then n=svc-go; else n="caller-$l"; fi
  docker build -q --build-context contract=out/contracts/strict -t "namuroh-s4-$n:strict" "$l" >/dev/null
  docker build -q --target gen-out --build-context contract=out/contracts/strict -o type=local,dest="out/gen-strict/$l" "$l" >/dev/null
done
cmp -s out/gen-strict/go/contract.go go/contract/contract.go && echo "INFO go: closed and open schemas generate identical code"
echo "INFO rust: deny_unknown_fields on $(grep -c deny_unknown_fields out/gen-strict/rust/contract.rs) types"
echo "INFO py: forbid_unknown_fields on $(grep -c forbid_unknown_fields out/gen-strict/py/contract.py || true) types"
docker run -d --name s4-strict-svc --network namuroh-s4_default --network-alias svc-go-strict -e EXTRA_FIELD=1 "namuroh-s4-svc-go:strict" >/dev/null
sleep 1
for c in rust ts py; do
  docker run --rm --network namuroh-s4_default -e SVC_URL=http://svc-go-strict:8000 "namuroh-s4-caller-$c:strict" 2>&1 | grep -E 'Manifest|contract doesn' || true
done
docker rm -f s4-strict-svc >/dev/null

echo
echo "== 7. Breaking changes: each language's unchanged code against regenerated types (step 4)"
./breaking.sh
echo "-- the Go lint with the unchanged contract:"
if docker build -q --target lint --build-context contract=contract go >/dev/null 2>&1; then echo "  go    lint   passes"; else echo "  go    lint   FAILS"; fi

echo
echo "== 8. Sizes"
docker image ls --format '{{.Repository}}:{{.Tag}} {{.Size}}' | grep -E '^namuroh-s4-.*:latest' | sort
docker compose --profile callers down --remove-orphans >/dev/null 2>&1
} 2>&1 | tee out/results.txt
