# TypeScript checks at a trust boundary (spike, #48)

> **Archived.** This spike's code is under the tag `archive/spike-ts-validator` (`git checkout archive/spike-ts-validator`), and isn't reused in v2; `results/` stays here. The steps below need that checkout, which also holds the quakes spike's files the build reads.

The evidence for ADR 0008's revision of 2026-12-19 (#48): what the generated TypeScript types let through, what Ajv refuses, what Ajv costs in the browser, and what a lone surrogate becomes in the database. Kept, like the other spikes, for the numbers the ADR cites; `results/` holds them, trimmed to what it quotes.

```sh
docker build -t tsval48-spike --build-context pages=contracts/pages --build-context quakes=spikes/quakes spikes/ts-validator
docker run --rm --network none tsval48-spike ./measure.sh     # results/measure.txt
docker rmi tsval48-spike
spikes/ts-validator/surrogate/run.sh                          # results/surrogate.txt, Oracle Free, about 2 minutes
```

- `src/hostile.ts`: 55 inputs, the generated types (a cast) against Ajv, and the renderer's old hand-written `isPage`.
- `src/query.ts`: 18 queries, four ways of reading them.
- `src/csp.ts`: Ajv's runtime compile under `--disallow-code-generation-from-strings`.
- `src/browser-ajv.ts`, `src/standalone.ts`: the browser bundle with Ajv compiling at runtime, and with Ajv's standalone code. `results/app-bundle.txt`: the app's bundle as built then.
- `src/start.ts`: Ajv's start cost in a cold process.
- `mutation-no-ajv.patch`, `mutation-no-body-check.patch`: the pages service with every Ajv check, or the body check alone, turned off. Its unit tests catch the first (`results/unit-mutation-no-ajv.summary.txt`), so `mutation-skip-unit-tests.patch` lets the image build to reach the conformance suite. Apply with `git apply`, run `tools/conformance/run.sh pages`, revert with `git apply -R`. Results: `results/conformance-*.summary.txt`.
- `surrogate/`: `run.sh` writes `"a\ud800b"` through the pages service's store into Oracle Free (`services/pages/test-db.sh`'s setup) and reads the bytes back; `rust/` and `go/` show what each language's reader does with them.
