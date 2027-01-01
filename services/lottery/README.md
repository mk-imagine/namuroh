# lottery

The lottery calculator (Phase 2, Stage 4, ADR 0025), Python's first service: the rules of Powerball and Mega Millions, by the date they took effect, entered by migration from the official group rules; what a play returns on average under them; and the current jackpots, which its job reads once a day where that's switched on. Its API is `contracts/lottery/` (ADR 0008).

**For demonstration and entertainment only: not financial, tax or legal advice.** Not affiliated with, endorsed by or connected to any lottery, whose official rules and results control. The contract's description says so too.

**Reached through the gateway alone,** at `/api/lottery/`, signed in or not (`PUBLIC_READS` in both compose files names the six reads below). The checks after a deploy are in `deploy/README.md`, "The lottery calculator".

- `GET /games`: each game's rules in force today, in UTC, by name: the first draw under them, a play's price, the matrix (5 white numbers of `white_max`, and one special one of `special_max`), the draw days, and the source with the day it was read.
- `GET /games/{game}`: one game's rules in full, such as `/games/powerball`. `on=2016-01-01` gives those in force on that day, today's by default. It adds:
  - each prize tier, with its odds, computed from the matrix, and its prize. The jackpot's has none. `prizes_apply` says where the prizes hold: "outside California", which pays every tier below the jackpot from a pool;
  - the multipliers offered (Power Play, the Megaplier, Mega Millions' own), with their odds, and whether California sells each: `yes`, `no` or `not confirmed`;
  - the annuity's terms.
- `GET /games/{game}/value?jackpot=1000000000`: a play's average return at an advertised jackpot, tier by tier and in all, before and after federal tax, for the play and for each dollar of its price; with the other winners to expect, and the chance of sharing the jackpot.
- `GET /games/{game}/curve`: the return for each dollar at up to 100 jackpots, from `min_jackpot` to `max_jackpot`, and the first jackpot at which a play returns its price, before and after tax, where one does.
- `GET /games/{game}/payout?jackpot=1000000000`: the jackpot as cash, against its yearly payments, for one winner: gross, tax and net, each payment, and what they're worth today.
- `GET /current`: each game's current jackpot and cash value, the draw they're for, when its sales close, when they were read (`as_of`), and what a play returns at them. The figures are `/value`'s own for that jackpot and cash value, under the rules and the tax year of the draw's day, with every other parameter at its default.
  - `games` is empty with the switch off, and a game is missing until its first jackpot is read (see "The stopgap").
  - A game is also missing while the rules in force on its draw's day have no sales model, as after every change of rules, until one is entered. `/value` counts no other tickets then, and says so in `tickets_from`; here the return would be too high with nothing to say it. The log names the game and its rules' first draw, once.
  - After a failure or a stop it's the last good jackpot, with its own `as_of`. That the job has stopped isn't in the answer: `feed-status` says so.
- **All six are public:** the service checks no token. HEAD too.
- **404** for a game it doesn't have, or a day before its first entered version. **400** for a query or path that breaks the contract, `cash` above `jackpot`, `min_jackpot` above `max_jackpot`, or an option the rules in force don't offer.
- **`Cache-Control: public, max-age=300`,** except `no-store` on an error, and on an answer to a request with other income (below).
- Every other path, unknown ones and a final slash included, and every other method, answers 401 with `WWW-Authenticate: Bearer`, so a caller learns nothing about which exist.

Money is in US dollars. A field that doesn't apply is left out, never null.

## The calculations (ADR 0025, section 3)

They are pure functions over the cached rules, so no request waits on anything:
- `odds.py`: a tier's odds, from the matrix;
- `tax.py`: the federal tax a prize adds to the year's other income;
- `annuity.py`: a jackpot's yearly payments, their worth today at a rate, and the two ways compared;
- `sales.py`: the other tickets in a draw, estimated from the jackpot;
- `value.py`: a play's return, the curve over the jackpot, and its break-evens.

**Each answer says what it assumes,** where it bears on it: the first draw under the rules used, the tax year, the filing status, the rate, whether the cash value was given or computed, where the prizes apply, and where the number of tickets comes from. An estimate adds the first and last draws it was fitted to, and their largest jackpot; on `/value`, its low and high numbers too. The rate is left out of `/value` with a given cash value, which needs none.

**Precision:**

| What | To | Why |
|---|---|---|
| Prizes, prices, advertised jackpots, each yearly payment before tax | a dollar | They are whole dollars |
| Cash values, taxes, what's left, present values | a cent | The money's own unit. Each net is its gross less its tax as shown |
| Average returns | a millionth of a dollar | The smallest tier returns little more than a tenth of a cent for each dollar |
| Chances, and the winners to expect | 6 significant digits | A small one isn't rounded to 0 |
| The rate at which both ways are equal | 4 decimals of a percent | |

**Other income is private.** `income` is in the request's address, so:
- an answer to a request with one other than 0 is `no-store`, for no cache to keep it (ADR 0026, section 2);
- no answer repeats it, and an answer logs nothing;
- a refusal names the parameter and the rule it broke, in the answer and in the log, never a value; a failure logs its type and place alone;
- the gateway and the proxy leave the query out of what they log when a request fails (`services/gateway/`, `services/proxy/`). The browser test sends one through each and searches every service's log for it.

**They run on the event loop** (ADR 0008, "Python as a server"), since the contract's limits keep them under ADR 0025's 20 ms. Each route's whole cost, its checks and its JSON included, 200 requests each in the image on namurim (arm64), 2026-12-30:

| Request | Median | Most |
|---|---|---|
| `/curve`, its defaults | 4.6 ms | 4.7 ms |
| `/curve`, 100 points from $60 million to $2.04 billion, as the screen asks | 6.1 ms | 6.3 ms |
| `/curve`, the dearest found: 100 points from $1 million to $10 billion, 2,000,000,000 tickets, Power Play | 8.0 ms | 8.3 ms |
| `/value` | 0.3 ms | 0.3 ms |
| `/payout` | 0.2 ms | 0.3 ms |

## The rules (ADR 0025, section 2)

All eight tables are read together, in one read-only transaction, before the service listens and every 10 minutes after (`lottery/rules.py`). No request takes a database session.

- **At start,** the read is tried again for up to 60 s. If it still fails, the service exits 1, for its restart policy to start it again. A service that listens has its rules.
- **A later read that fails,** or that brings rows the service can't answer from (no version, a version with no jackpot tier, a tax year with no brackets or none from $0, a filing status in the contract with no tax year, an amount that isn't whole dollars), changes nothing: the last good copy stays, and the log says why.
- **A new version** lands by migration and is served within 10 minutes, ahead of its first draw.
- The tax tables and the sales models are read with the rules, for the calculations. A draw is taxed at the newest year entered that isn't after its own: the year of `on`, or of today in UTC. So a year entered early waits for January 1. Before every year entered, it's the oldest. Each answer names the year it used.
- **Each November,** `.github/workflows/tax-reminder.yaml` opens an issue if the next year's tax isn't entered. It lists the steps, and asks for the yearly refit of the sales models too (ADR 0025, section 1).

### The sources and their terms

The figures are facts restated, never text or charts copied. Each version's own `source` and `read_on` come with its answer, and its migration (`migrations/svc_lottery/`) says which rule each figure is from.

| Figures | Source | Read | Its terms |
|---|---|---|---|
| Powerball's rules, from 2015-10-07 and 2021-08-23 | The Powerball Group Rules (Multi-State Lottery Association), in Florida's and Ohio's copies | 2026-12-30 | Florida's site bars reproduction without consent; Ohio's, the state's code, permits it. Facts restated, nothing copied |
| Mega Millions' rules, from 2017-10-31 and 2025-04-08 | The Mega Millions Group Rules (Multi-State Lottery Association), in Louisiana's and Kentucky's copies; the Virginia Lottery's and Washington's for what those leave out | 2026-12-30 | Louisiana's and Kentucky's sites allow personal, non-commercial use; Virginia's has no clause on it; Washington's, the state's code, permits it. Facts restated, nothing copied |
| 2026's federal tax brackets and standard deductions | Rev. Proc. 2025-32, Internal Revenue Service | 2026-12-30 | A US government work, in the public domain |
| 2027's | Rev. Proc. 2026-35, Internal Revenue Service | 2026-12-31 | As 2026's |
| The sales models: tickets sold at a jackpot | Fitted by hand, once a year, to the sales [LottoReport](https://www.lottoreport.com/salescomparison.htm) lists for each draw (`spikes/lottery-sales/`) | 2026-12-29 | None found, and no robots.txt. A hobby site, which names no source for its figures. Only the fitted numbers are kept, never its tables |

The terms were read 2026-12-20, LottoReport's 2026-12-29. Every figure here is entered by hand. The current jackpots alone are fetched, by the stopgap.

## The stopgap: California's current jackpots (ADR 0025, section 5; ADR 0021)

A job inside the service reads each game's coming jackpot and its cash value from the JSON that calottery.com's own pages load, never a page itself. **The site's terms forbid automated use of it,** so the job is behind a switch, `FEED`, off by default, and it's stricter than ADR 0021 asks. Production's compose file says `off`.

| Source | Checked | robots.txt | License, credit | Rate rules |
|---|---|---|---|---|
| The California Lottery, `www.calottery.com/api/DrawGameApi/DrawGamePastDrawResults/{game}/{page}/{size}` | The terms 2026-12-17; robots.txt and the JSON 2026-12-31 | Excludes nothing under `/api/` | The terms of service forbid automated use of the site for any purpose (§12, §16): the stopgap is recorded as against them. `/current` names the source, "California Lottery" | None read. It answers with no `ETag` and no `Last-Modified`, so never a 304 |

Checked again yearly, or when the site changes.

- **Once a day, at 10:00 UTC,** 2 or 3 am Pacific, after the evening's draws: one request for each game whose rules are entered, Powerball (12) and Mega Millions (15), one after the other. A run is due when the last 10:00 UTC is later than the last try, and the try is stored, in `feed_state`, before the first request. So no restart, deploy, crash or second instance asks again that day, whatever became of the run. Switched on with no try stored, it asks at once.
- **Each request** connects within 5 s and is whole within 30 s, says who it is (`namuroh-lottery/1 (+https://namuroh.com)`), takes gzip, and reads up to 256 KiB, about 20 times the largest answer seen. A network error, a timeout or a 5xx is tried again, 3 times in all, about 2 s and then 4 s apart; the run then counts as failed, and the other game is still read.
- **It stops** at the first answer that isn't a good one, and doesn't ask for the next game: any other status (a 429 and a redirect too, neither one followed up), anything that isn't the JSON `feed.schema.json` describes, and figures that don't fit: another game, a day the game doesn't draw on, a cash value above the jackpot, a jackpot under $1 million, or a last draw whose numbers don't fit the rules in force, which is how new rules that no migration has entered show. An answer the tables' own checks refuse is a stop too. The reason it stores and logs keeps a refusal's status and its first line, if that's text: `status 403: egress: not allowed` is the egress proxy's own, not the source's. It stays stopped, across restarts and deploys, until a person runs `feed-clear`.
- **A jackpot that isn't in yet isn't a stop:** null, 0, or for a draw whose sales have closed. Nothing is written for that game, and `checked_ms` doesn't move.
- **A good answer** is written with the state row in one transaction, which locks that row first (`FOR UPDATE NOWAIT`). If the write fails, what the run found stays in memory and is written at the next look, within 10 minutes; nothing is asked meanwhile.
- **What requests see** is in memory: read before the service listens, every 10 minutes, and after each write. So `/current` takes no database session.
- On SIGTERM a request in flight is dropped, and a write that has started finishes.

**Two commands,** run in the service's container:

| Command | Does |
|---|---|
| `python -P -m lottery feed-status` | Prints `FEED AGE_HOURS STOPPED`: `on 13.4 0`, or `off 0 0` with the switch off. The age is the last run's that read every game's jackpot, or since the service started before the first; `1` is stopped. It asks the liveness listener's `/feed`, which answers from memory: no session, no password. It exits 1 when the service doesn't answer, or hasn't read the state yet |
| `python -P -m lottery feed-clear` | Ends a stop, and says what it was: `deploy/README.md`, "The lottery calculator" |

**Only production's compose file names calottery.com,** as the host that `lottery-egress` asks: the service's own proxy, which passes on those two games' requests and nothing else (`services/egress`). `FEED_URL` has no default, and names the proxy in production, the local stack and CI alike. In the last two the proxy asks `lottery-feed`, a stand-in with made-up figures in the same shape (`tools/fixtures/lottery_feed.py`). The tests run a stub of their own (`tests/feeds.py`). Started with `LOTTERY_FEED_ANSWER` set, the stand-in answers something else: `403`, `429`, `500`, `302`, `challenge` (a page in the JSON's place), `changed` (another shape), or `not-in`.

**What to know of its answers:**
- An amount is written `165000000.0`. A date carries a `T08:00:00` that means nothing. The closing time is Pacific, with no zone.
- With no next draw, the draw is number 0 on `0001-01-01`, and its amounts are null.
- The winning numbers are an object, keyed from 0 for some games and from 1 for others, each number a string.
- Not established: what it says between a draw and the next jackpot, which the job logs when it meets it; and whether a page of one draw is answered as the page of two the spike read was.

The helpline in the screen's notice (ADR 0026) is from [California's Office of Problem Gambling](https://www.cdph.ca.gov/Programs/OPG/Pages/opg-landing.aspx), read 2026-12-30: "Text 'SUPPORT' to 53342 or call 1-800-GAMBLER", with "free and confidential support".

## Files

- `namuroh/`: what every Python service shares (ADR 0008): requests checked against the contract at runtime, the error shape and the refusals, the settings, a pool and its retry, the log, the probe, the event loop's watch. Its `__init__.py` says which file holds what. It moves to `libs/python/` when a second service needs it.
- `lottery/`: the service. `__main__.py` (the process, its shutdown and its commands), `app.py` (the routes), `rules.py` (the rules and their cache), `job.py` (the stopgap's daily job), `feed.py` (its request, and what an answer means), `db.py` (the pools, the tables' rows as types, and the job's writes), `clock.py`, `config.py`, and the calculations' five (above).
- `feed.schema.json`: what the service reads of its source's answer, checked before anything else.
- `lottery/contract.py`: the types generated from the contract by datamodel-code-generator, committed for editors and review; `tools/contracts/check.sh --write` regenerates it, and builds generate their own.
- `tests/`, `test-db/`: the unit tests and the database tests. Changing them changes no release image.
- Its tables are in `migrations/svc_lottery/`, its users in `migrations/_admin/` (044 to 047). The runtime user, `svc_lottery_app`, holds Oracle's `read` privilege on the eight tables of rules (#224): it only queries them, so not `select`, which also takes locks. On the two its job writes it holds what each write needs: `select` and `update` on `feed_state`, whose row it locks, and `select`, `insert` and `update` on `jackpots`. It holds nothing else. Its profile is `svc_app_3`.

## Configuration

| Variable | Holds |
|---|---|
| `DB_DSN` | A full connect descriptor: plain TCP locally, TLS in the cloud |
| `DB_USER`, `DB_PASSWORD` | The runtime user, `svc_lottery_app`. `DB_PASSWORD_FILE` instead names a file, as production hands it over (ADR 0013) |
| `DB_SCHEMA` | `svc_lottery` |
| `DB_POOL_MAX` | Both pools' maximum together, 3 by default: the runtime user's profile cap (`svc_app_3`); at least 2 |
| `DB_IDLE_TIMEOUT` | Seconds of no use before a session is closed, 60 |
| `DB_REQUEST_WAIT` | Seconds a caller waits for a session, 5, then 503 |
| `FEED` | The stopgap's switch, `on` or `off`; `off` by default. Quoted in a compose file, where a bare `on` is a boolean |
| `FEED_URL` | Its address, less `/{game}/1/1`: in the compose files, its path on `lottery-egress`. No default, and needed when it's on |

A setting that's missing or wrong stops it at once, with exit code 2. It listens on 8080. `python -P -m namuroh.healthcheck`, Compose's check, asks the liveness listener on `127.0.0.1:8081`, inside the container alone: 200 while the API listens, and no log line. Each check starts an interpreter, so it runs every second until the service is up, then every 30 s.

**Memory:** 35 MiB idle, and 52 MiB at its most, under 64 clients at once asking for the dearest curve and the other reads for 25 s (the container's own count, on namurim, 2026-12-31). Both compose files cap it at 256 MiB (`mem_limit`), five times that; past it, the kernel stops the service and its restart policy starts it again.

It writes no file, so it runs read-only with no tmpfs. The log is one JSON object a line on stdout, uvicorn's and asyncio's lines included, and nothing on stderr. A refused request is logged by its parameter and the rule it broke, never by what was sent.

## The pools (ADR 0010)

python-oracledb, in thin mode (ADR 0002), on its asyncio API: two pools as the one runtime user, whose maximums add up to `DB_POOL_MAX`. One session is for background work, the rules' refresh and the job; the rest are for requests, which take none yet. Each has a minimum of 0 and closes an idle session after `DB_IDLE_TIMEOUT`, so between refreshes the service holds none. A refused session (`ORA-02391` at the cap, a listener's refusal) or a failing network is retried with backoff for about 3 s; a wrong password, a locked or expired account, or no `create session` isn't.

## Build and tests

```sh
docker build --build-context contract=contracts/lottery services/lottery                 # the image
docker build --target test --build-context contract=contracts/lottery services/lottery   # mypy --strict and the unit tests
services/lottery/test-db.sh                                                              # the database tests
tools/conformance/run.sh lottery                                                         # the conformance suite
```

- **The unit tests** (`tests/`) run without a database or the internet: requests against a contract of the tests' own, with the hostile bodies and queries of the Python service spike; no refusal or log line repeating what was sent; every route over fixture rows, checked against the contract; the odds against those the games' rules print; the calculations against ADR 0025's own results, with the entered tax tables and both sales models; each parameter's default, range and order; that other income reaches no log line, refusal or cache; the cache (a failed or bad read keeping the last good copy, the first read's retries and its end); the pools' settings and retry; the probe; the log, stderr empty; the process, from its first read to SIGTERM; and the stopgap, against a stub source: what each answer means, each limit and retry of the request, and the job over tables in memory.
- **The database tests** (`test-db/`) run against a throwaway Oracle Free with the repository's migrations applied, as `svc_lottery_app`: its grants, and that it changes and locks no rule; the profile refusing a fourth session; the pools, idle and full; a read as of one moment; a killed session; each entered version's answer against its rules' own odds, prizes and share of sales; each calculation, over the entered rules, against ADR 0025's results; and the job against a stub source, with the service's own process and commands: a restart and a crash that don't ask again, a stop only `feed-clear` ends, two instances, and both pools at work at once.

The lock files are made in a container:

```sh
docker run --rm -v "$PWD/services/lottery:/w" -w /w python:3.15-slim-trixie sh -c 'pip install -q pip-tools &&
  C="pip-compile -q --generate-hashes --allow-unsafe --strip-extras --no-emit-index-url" &&
  $C -o requirements.txt requirements.in && $C -o requirements-dev.txt requirements-dev.in &&
  $C -o gen/requirements.txt gen/requirements.in'
```
