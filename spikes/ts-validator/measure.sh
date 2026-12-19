#!/bin/sh
# Runs inside the spike's image. Prints every result the README quotes.
set -eu
cd /app
echo "== hostile inputs"; node src/hostile.ts
echo; echo "== query strings"; node src/query.ts
echo; echo "== code generation under a no-eval policy"
node src/csp.ts
node --disallow-code-generation-from-strings src/csp.ts
mkdir -p out
echo; echo "== browser bundles (esbuild, minified, ES2022, browser)"
node src/standalone.ts
printf 'export const x = 1;\n' > out/empty.js
esbuild out/empty.js --bundle --minify --format=esm --platform=browser --target=es2022 --outfile=out/b-empty.js --log-level=warning
esbuild src/browser-ajv.ts --bundle --minify --format=esm --platform=browser --target=es2022 --outfile=out/b-ajv.js --log-level=warning
esbuild out/standalone-validators.js --bundle --minify --format=esm --platform=browser --target=es2022 --outfile=out/b-standalone.js --log-level=warning
for f in out/b-ajv.js out/b-standalone.js; do
  echo "$f: $(wc -c < $f) bytes minified, $(gzip -9c $f | wc -c) gzipped; new Function sites: $(grep -o 'new Function' $f | wc -l)"
done
echo; echo "== Ajv's start cost in Node, cold process (5 runs)"
for i in 1 2 3 4 5; do node src/start.ts; done
echo; echo "== runtime packages"
du -sh node_modules/ajv node_modules/ajv-formats node_modules/fast-deep-equal node_modules/fast-uri node_modules/json-schema-traverse node_modules/require-from-string 2>/dev/null
