Test-only RSA keys, copied from `services/gateway/testdata/`, for the key cache's unit tests (`src/token.rs`). They sign nothing outside those tests and are trusted by nothing.

`2.5_day.sample.json` is one fetch of USGS's `2.5_day.geojson` feed, 2026-12-18 22:42 UTC: public domain, U.S. Geological Survey. The fetch tests and the local stub serve it.
