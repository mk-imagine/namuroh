# dependabot

Checks that `.github/dependabot.yml` lists the folder of every manifest in the repository, so each pin gets a PR for each new release (ADR 0016, #72). A new service that forgets its folder, such as a Rust service pinning `oracledb` in its `Cargo.toml`, fails CI's `dependabot` job. A listed folder whose manifest is gone fails too. Standard library only.

```sh
python3 tools/dependabot/check_coverage.py                              # exit 1 on a gap
python3 -m unittest discover -s tools/dependabot -p 'test_*.py'         # offline tests
```

Manifests: `Dockerfile` (docker), `go.mod` (gomod), `Cargo.toml` (cargo), `requirements.in` (pip), `package.json` (npm). Files under `spikes/` and `testdata/` folders are skipped, and so is `compose.yaml`: Oracle Free follows production by hand (ADR 0016). It reads only the subset of YAML `dependabot.yml` uses: `package-ecosystem`, `directory` and `directories`.
