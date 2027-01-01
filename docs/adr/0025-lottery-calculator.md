# ADR 0025: The lottery calculator: its data, schema, math and slices

**Status:** Accepted (2026-12-22). Proposed 2026-12-20; revised before acceptance, 2026-12-22: New York dropped, and California's stopgap as the source of draws, jackpots and payouts. **Revised 2026-12-28** (proposed and accepted the same day): from slice 1's build plan: each route's query parameters, with `min_jackpot` above `max_jackpot` refused and an `on` before a game's first version not found; the curve's set prizes at two values, with and without Power Play's 10X; the rules and tax tables cached together, read before the service listens, through the pool for background work; query values never logged; the places table completed; and the `5.0` check marked done (#201). **Revised 2026-12-29** (proposed and accepted the same day): a rule version is entered by one migration, a single PL/SQL block, after a check of the runner's insert forms (#201). **Revised again 2026-12-29** (proposed and accepted the same day): the other tickets in a draw are estimated from the jackpot unless given; the answers show the other winners to expect and the chance of sharing; the break-even search follows a return that can fall again (#201). **Revised 2026-12-30** (proposed and accepted the same day): Powerball's payments round down to $1,000 as Mega Millions' do, and what rounding leaves goes into the first payment (#201). **Revised again 2026-12-30 by ADR 0026:** what the assumed rate changes; no break-even where the estimated tickets meet their limit; the fit's dates, the data's largest jackpot and the tax year in the answers; the rate at which cash and payments are equal, only for a given cash value; what Mega Millions returns with estimated sales. **Revised 2026-12-31** (proposed and accepted the same day): an answer to a request that gives other income is `no-store`; and the runtime user gets `read`, not `select`, on the eight tables it only queries (#201). **Revised again 2026-12-31** (proposed and accepted the same day): the notice is short, and what else it said stands where it applies; slice 3 adds a card for each game (#201). **Revised again 2026-12-31** (accepted 2027-01-01): 2027's tax tables, and what they change here (#201). **Revised again 2026-12-31** (accepted 2027-01-01): from slice 3's spike and build plan: `feed_state` and `jackpots`, their grants, and what the drill does with them (#201). **Revised again 2026-12-31** (accepted 2027-01-01): from the same: what California's JSON holds; the public read `/current`; a daily run at a fixed hour, counted from the last try; what stops the job, and that a jackpot not in yet doesn't; `feed-status` and `feed-clear`; and slice 3's order, the cards before past draws and payouts (#201). **Revised 2027-01-01** (proposed and accepted the same day): a draw is taxed at its own year's figures, so a year entered early waits for January 1; and an issue each November asks for the next year's figures and the refit of the ticket sales (#201). **Revised again 2027-01-01** (proposed): the job asks California through its own egress proxy, and a stop's reason keeps the first line of a refusal (#201).
**Spikes:** py-service, for the platform. Results in `spikes/py-service/README.md`; its code is under the tag `archive/spike-py-service`. lottery-sales, for the estimated ticket sales: `spikes/lottery-sales/`. The data research for #201 (2026-12-20), which read the official rules and terms; its sources go in the service's README (below). California's JSON was read on 2026-12-31, 8 requests in all; what it holds is in 5 and in the service's README.
**Revises:**
- ADR 0006 and ADR 0020: `SERVICES` and `PUBLIC_READS` gain `lottery`.
- ADR 0009: the drill checks the lottery's runtime user.
- ADR 0010: the lottery is built at its planned 3 sessions, in two pools.
- ADR 0021: New York's row in the terms table, considered and dropped; California's row, the stopgap behind its switch, and what comes before the switch is first on.
- ADR 0022: the hourly check reads the lottery too.

**Issue:** #201.

Python as a service platform is decided apart, as revisions to ADRs 0008, 0007, 0002 and 0010 (proposed 2026-12-20, accepted 2026-12-22). This ADR builds on them.

## Context

Stage 4's lottery calculator is the first Python service. The plan's goal is "a demonstration of why playing the lottery is a net loss: each game's expected return". Its data was decided on 2026-12-17, after #196:
- the correct fix is permission or a feed, asked of the California Lottery and LotteryUSA;
- the base, always on, is Powerball's and Mega Millions' rules entered by hand, with New York's winning numbers "once its license is confirmed";
- a stopgap fetch from the California Lottery's site sits behind a switch: jackpots, payouts per tier and California-only games, from the JSON its own pages load.

The research of 2026-12-20 found:
- **No permitted automated source for a jackpot.** New York publishes winning numbers only. powerball.com's terms bar reproducing its content without MUSL's consent. MUSL's API is "for noncommercial use only", under terms not read.
- **No official source for ticket sales per draw**, which shared jackpots need.
- **New York's terms grant a license and require no attribution.** They also carry a clause against access "by using an automated device, script, bot, spider, crawler or scraper", under a section its own preamble scopes to public comments and uploads. Whether it covers reading the API was left unconfirmed.

**Decided 2026-12-22, before acceptance:**
- **New York's open data is dropped.** Its clause stays unconfirmed, with no request sent, so nothing is fetched from data.ny.gov.
- **California's stopgap becomes the source** of draws, jackpots, payouts per tier and California-only games, behind its switch, as the plan decided on 2026-12-17.
- **No request is planned** to the Powerball or Mega Millions groups, or to New York.

Undecided were:
1. what's entered by hand, from which rules, and how past draws keep the rules in force on their date;
2. the schema: its constraints, users and grants;
3. the math, and the limits of its data;
4. the contract, slice 1's routes and what is public;
5. California's stopgap, and the ticket check;
6. the alarms;
7. the notice;
8. tickets and privacy;
9. the places in the repository;
10. the slices.

## Decision

### 1. The data: rules by hand; draws, jackpots and California's payouts from its stopgap, behind its switch

| What | From | How | Slice |
|---|---|---|---|
| Each game's rules: price, matrix, draw days, tiers and their national fixed prizes, multiplier options and their odds, annuity terms | The official group rules, as state lotteries publish them (below) | A migration per rule version, with the source and the date read. A version fills four tables and the runner takes one statement a file (`tools/migrate/README.md`), so the file is one anonymous PL/SQL block, inserting into the four in key order: a version lands whole or not at all (revision 2026-12-29, #201) | 1 |
| Federal income tax: each year's brackets and standard deductions, single and joint | The IRS's revenue procedure for the year: 2025-32 §§4.01 and 4.14 for 2026, and 2026-35 §§3.01 and 3.15 for 2027 (revision 2026-12-31, #201) | A migration per tax year, likewise one block over its two tables, entered as soon as the IRS publishes the year's figures (below) (revision 2027-01-01, #201) | 1 |
| California's tax on its own prizes: none | Gov. Code §8880.68 | The math has no state step; the screen says so (revision 2026-12-31, #201) | 1 |
| Winning numbers, each draw's payouts per tier in California, the current jackpots, and California-only games | California's stopgap: the JSON calottery.com's own pages load (`/api/DrawGameApi/...`) | The service's daily job, behind its switch, off by default (5). The JSON's shape is read first, by a spike | 3 |
| Today's jackpot | California's current jackpot, with the switch on | Shown as "today" beside the curve. With the switch off there is none: the user gives a jackpot, and the curve covers the range (3) | 3 |
| The cash value | The user, or computed | The given `cash`, or the annuity's present value at a rate: 5% a year by default, labeled as an assumption (3) | 1 |
| Ticket sales per draw | No official source. Estimated from the jackpot, by a formula fitted by hand once a year to LottoReport's published sales (below) | The user's number of other tickets, or else the estimate, labeled as one (3). Only the fitted numbers are entered, by migration; the service never fetches that site (revision 2026-12-29, #201) | 1 |
| Winners per tier | No official source this service may use | Not used | – |
| California's pool shares, and how it applies Mega Millions' multiplier | calottery.com alone | Whatever the JSON holds of them is known after the spike; nothing is assumed | 3 |

**With the switch off,** the page shows the base alone: Powerball's and Mega Millions' hand-entered rules, and the curve over the jackpot's size. Nothing from California is fetched or shown.

**The rule versions entered in slice 1,** each with its first draw, so a past draw is read under the rules then in force:

| Game | First draw | Price | Matrix | Draw days | What changed | Source |
|---|---|---|---|---|---|---|
| Powerball | 2015-10-07 | $2; Power Play +$1 | 5 of 69 + 1 of 26 | Wed, Sat | the matrix; 4 + PB from $10,000 to $50,000; Power Play's 10X; the annuity's yearly rise from 4% to 5% | the Powerball Group Rules of June 16, 2022 (Florida's and Ohio's copies), with Ohio's comments for the dates |
| Powerball | 2021-08-23 | the same | the same | Mon, Wed, Sat | Monday draws | the same, Rule 35.1(a) |
| Mega Millions | 2017-10-31 | $2; Megaplier +$1 | 5 of 70 + 1 of 25 | Tue, Fri | the matrix, the price, the prizes | the M2G2 rules effective April 21, 2020 (Louisiana's copy) |
| Mega Millions | 2025-04-08 | $5, multiplier included | 5 of 70 + 1 of 24 | Tue, Fri | the price; a multiplier assigned to each play at purchase; the Megaplier ended | the M2G2 rules of January 9, 2025 (Kentucky's copy), with Virginia's Director's Order 87 (2026) for the multiplier's odds |

The prizes in those versions:
- **Powerball, both versions:** $1,000,000, $50,000, $100, $100, $7, $7, $4, $4.
  - **Annuity payments** may be rounded down to $1,000 (Rule 30.1(e)), and are here: the rules name no other step (revision 2026-12-30, #201).
  - **Power Play:** 2X 24, 3X 13, 4X 3, 5X 2 and 10X 1, of 43. The 10X is in play only when the initially advertised annuity is $150 million or less; without it, the weights are of 42.
  - **Match 5 with Power Play** pays $2,000,000 at any multiplier; the jackpot is never multiplied.
- **Mega Millions, 2017:** $1,000,000, $10,000, $500, $200, $10, $10, $4, $2.
  - **The Megaplier:** 5X 1, 4X 3, 3X 6 and 2X 5, of 15. It multiplies every set prize, Match 5 included.
- **Mega Millions, 2025:** $1,000,000, $10,000, $500, $200, $10, $10, $7, $5.
  - **The multiplier** is assigned per play: 2X 15, 3X 10, 4X 4, 5X 2 and 10X 1, of 32. It multiplies every set prize, Match 5 included.
  - **Annuity payments** are rounded down to $1,000. For the 2025 version, that is the 2020 rules' wording: the 2025 rules leave it to the group's procedures, and Washington's say "to the nearest even $1,000" (revision 2026-12-30, #201).

**Power Play and the Megaplier are shown, labeled:** Power Play "not sold in California", the Megaplier "not confirmed as sold in California". Both are part of their games' rules, and the labels keep the California framing true. **Double Play is left out:** it isn't sold in California.

**Each migration cites its source:** the document's title and issuer, the address it was read from, and the date read, in its comment and in the version's `source` and `read_on`. The figures are facts restated, never text or charts copied: powerball.com's terms bar copying.

A test recomputes each version against the rules' own figures, so a typing slip fails the build:
- its odds from its matrix, against the rules' printed odds;
- its set prizes' return against the rules' own share of sales: Powerball 15.99%, Mega Millions 22.37% in 2025.

**Sources for ticket sales, as researched 2026-12-29** (revision 2026-12-29, #201). No official source gives national sales per draw. What exists:

| Source | What it holds | How far to trust it | Its terms | Use here |
|---|---|---|---|---|
| [LottoReport](https://www.lottoreport.com/salescomparison.htm), a hobby site | US sales and the jackpot for every draw of both games, for over 20 years, up to the last draw | It names no source and has typing slips in dates and figures. A published paper and a preprint rest on it, and estimates from winner counts agree with it (Evidence) | None found, and no robots.txt | **The yearly fit,** read by hand |
| [The replication package](https://zenodo.org/records/10850867) of Lockwood, Allcott, Taubinsky and Sial (*Review of Economic Studies*, 2024) | LottoReport's sales, by state and in total, February 2010 to March 2020, cleaned | As LottoReport's | CC BY 4.0 | The long trend, and test data that can be kept in the repository, with credit |
| [Texas Lottery's draw reports](https://www.texaslottery.com/export/sites/lottery/Games/Powerball/draw_sales.html) | Texas sales per draw, both games, about the last six months | Official, unaudited; one state, with no jackpot | No reproduction without written permission | None; a check by eye |
| Winner counts per tier, on powerball.com's draw pages | National winners of each prize. Divided by the tier's odds, they give the tickets sold | Official; within about 7% for one draw | No reproduction without consent | None; a check by eye |
| [Lotto Simulation](https://lottosimulation.com/us/how-many-powerball-tickets-are-sold) | Powerball tickets by jackpot band, estimated from winner counts since 2019 | Independent of LottoReport's figures | Not read | A check of LottoReport |
| La Fleur's | Sales by state, game and week | The industry's standard | Paid, and restricted | None |

Papers on sales against the jackpot: the one above, with sales' logarithm close to linear in the jackpot; [Kim and Skiena (2021)](https://arxiv.org/abs/2101.04242), a quadratic fitted to LottoReport's Powerball sales; [Abrams and Garibaldi (2010)](https://arxiv.org/abs/2507.01993), who warn that no model holds for arbitrarily large jackpots; and [Grote and Matheson's survey](https://hcapps.holycross.edu/hcs/RePEc/hcx/HC1109-Grote-Matheson_LiteratureReview.pdf). A working paper on Mega Millions' $5 price (Hansen, Misra and Singh) is known only from articles about it.

*Not entered yet,* until their figures are checked against a primary source:
- **Powerball before 2015-10-07** (5 of 59 + 1 of 35). Its earliest verified date is a rules amendment of January 22, 2014. Its prizes were read from a draw page and assigned to tiers by row order.
- **Mega Millions from 2013-10-22** (5 of 75 + 1 of 15, $1). The Megaplier odds recorded for it look wrong (5X the likeliest).

Draws are stored only for dates an entered version covers: Powerball from 2015-10-07, Mega Millions from 2017-10-31.

*Assumed, checked at entry:*
- Power Play's odds and its $150 million rule held from 2015-10-07. The research read them in the 2022 rules, and found the prize chart unchanged by the amendments of 2016 to 2019.
- Mega Millions' 2017 annuity terms are in the 2020 rules' Rule 30.

**Entering the next rule change:** a game's change of rules is a migration with the new version, one PL/SQL block, before its first draw. Until then, the stopgap refuses that draw as invalid (5), which stops it and raises the alarm.

**Entering the next tax year** (revision 2027-01-01, #201): the IRS usually publishes a year's figures in October or November of the year before. They're entered then, and apply by themselves from January 1 (3).
- **An issue asks for them,** and for the yearly refit of the ticket sales (3). A scheduled workflow, `.github/workflows/tax-reminder.yaml`, runs six times from mid-November through December, and opens the issue if no migration enters the next year's tax. It opens no second one while that one is open. It reads the repository alone and asks no outside site, so it can't say whether the IRS has published.
- **The issue lists the steps,** among them the two IRS documents to compare, the migration to copy and the tests that hold the printed figures.
- **It can be off without a word:** in a public repository, GitHub turns a scheduled workflow off after 60 days with no activity. The page is the second sign: from January 1 it says that the year's tax isn't entered (ADR 0026, 6).

### 2. The schema: `svc_lottery`, with the rules' bounds checked by the database

| Table | Holds |
|---|---|
| `games` | `game_id` (`powerball`, `mega-millions`), `name` |
| `rule_versions` | `version_id`, `game_id`, `first_draw`, `price_cents`, `white_max`, `special_max`, `draw_days` (a 7-letter mask, Monday first: `YNYNNYN`), `annuity_payments`, `annuity_rise_pct`, `annuity_round` (dollars), `source`, `read_on`. Unique `(game_id, first_draw)` |
| `tiers` | `(version_id, white, special)`: the match, 0–5 whites and 0 or 1 special; `rank` (1 is the jackpot); `prize_cents`, absent for the jackpot |
| `options` | `(version_id, option_id)`: `power-play`, `megaplier` or `multiplier`; `price_cents` (0 when included); `drawn` (Y when drawn per draw, N when assigned per play); `match5_cents` (set when Match 5 pays a fixed amount); `ten_x_max_cents` (the advertised annuity at or below which the 10X is in play) |
| `option_values` | `(version_id, option_id, multiplier)`: `weight`; `conditional` (Y for Power Play's 10X) |
| `tax_brackets` | `(tax_year, filing, lower_cents)`: `rate_pct`; and `tax_years` `(tax_year, filing)`: `standard_cents`, `source`, `read_on` |
| `sales_models` | `(version_id, fitted_to)`: `fitted_from`, `draws` (how many it was fitted to), `base_tickets`, `growth` (per $1 billion of advertised jackpot), `low_factor`, `high_factor`, `largest_jackpot_cents`, `source`, `read_on` (revision 2026-12-29, #201) |
| `jackpots` (slice 3) | `(game_id, draw_date)`: the version and its bounds, `jackpot_cents`, `cash_cents`, `closes_ms` (when California stops selling tickets for the draw), `fetched_ms`. The coming draw's row is the current jackpot; none is deleted (revision 2026-12-31, #201) |
| `feed_state` (slice 3) | One row, for the one source: `tried_ms`, `checked_ms`, `failures`, `last_error`, and `stopped_ms` with `stopped_why`, both or neither (revision 2026-12-31, #201) |
| `draws` (slice 3, after the cards) | `version_id` and its bounds, `w1`–`w5`, `special`, `fetched_ms`. Its key holds the draw's number, not its date alone: Daily 3 draws twice a day. It's designed with California's payouts per tier and its own games (revision 2026-12-31, #201) |
| `tickets` (slice 4) | `ticket_id` (identity), `namuroh_uid`, `game_id`, `draw_date`, `version_id`, `w1`–`w5`, `special`, `option_id` and `multiplier` (Mega Millions': from the ticket), `price_cents` (from the version, not typed), `created_ms` |
| `ticket_counts` (slice 4) | `namuroh_uid`, `n`: the per-user cap |
| `ticket_results` (slice 4) | `ticket_id` (cascades on delete), `white`, `special`, `rank` (absent for no prize), `prize_cents` (California's published payout for that tier in that draw; absent for no prize, for the jackpot, and until the payout is stored), `checked_ms` |

**Numbers checked against their own game's rules, in the database.** `jackpots`, `draws` and `tickets` reference `rule_versions` by a composite foreign key on a unique superkey, `(version_id, game_id, white_max, special_max, first_draw, draw_days)`. Each row carries those columns, so plain check constraints can read the bounds:
- `1 <= w1 and w1 < w2 and w2 < w3 and w3 < w4 and w4 < w5 and w5 <= white_max`: in range, distinct, and stored in order;
- `special between 1 and special_max`;
- `draw_date >= first_draw`, `draw_date = trunc(draw_date)`;
- a draw day: `substr(draw_days, mod(draw_date - date '2000-01-03', 7) + 1, 1) = 'Y'`. 2000-01-03 was a Monday; no `to_char`, which depends on the session's settings;
- a jackpot: its cash value above 0 and at most the jackpot, and read before its draw's sales closed (revision 2026-12-31, #201);
- a ticket's multiplier, if any, is one of the version's values: a composite foreign key `(version_id, option_id, multiplier)` to `option_values`, with `option_id` and `multiplier` both set or both absent.

The upper bound, that a draw falls before the next version's first draw, isn't a check constraint: a check can't read another row. The service picks the version in force on a date. Its database test checks that every stored jackpot, draw and ticket has the latest version whose `first_draw` is on or before its date.

**Strings:**
- `game_id` and `option_id` are checked by `regexp_like` against the contract's pattern, and also by `instr(x, chr(10)) = 0`: Oracle's `$` matches before a final newline, which the contract's pattern refuses (the Python spike measured it).
- `namuroh_uid` is a lowercase UUID, checked by pattern and by length 36.

**Users** (`migrations/_admin/044` to `047`, after quake watch's 039 to 043):
- `SVC_LOTTERY` owns the schema, on profile `svc_owner`;
- `SVC_LOTTERY_APP` is the runtime user, on profile `svc_app_3`: 2 sessions for requests and 1 for background work, in two pools (ADR 0010 as revised), each with a minimum of 0. The background pool reads the rules from slice 1 (below), and also runs the job from slice 3 (revision 2026-12-28, #201).

Passwords come as `MIG_SVC_LOTTERY_PASSWORD_FILE` and `MIG_SVC_LOTTERY_APP_PASSWORD_FILE`.

**Grants, table by table, never a schema privilege** (#224):

| Table | The runtime user |
|---|---|
| `games`, `rule_versions`, `tiers`, `options`, `option_values`, `tax_years`, `tax_brackets`, `sales_models` | `read`, which allows queries and nothing more; `select` would allow locks too (revision 2026-12-31, #201). Rules, and the fitted sales, change by migration alone |
| `feed_state` | `select, update`: the job locks its row, which `read` doesn't allow. A source is added by migration alone (revision 2026-12-31, #201) |
| `jackpots`, `draws` | `select, insert, update`: a row may be corrected; none is deleted. Oracle refuses a `merge`, or an update by key, without `select` (`sql92_security`, checked on Oracle Free 2026-12-31; revision 2026-12-31, #201) |
| `tickets` | `select, insert, delete` |
| `ticket_counts` | `select, insert, update` |
| `ticket_results` | `select, insert, update, delete` |

**The rules and the tax tables are cached in the service, together:** read at start, then every 10 minutes, through the background pool, keeping the last good copy if a read fails. A request then needs no session for the rules, so in slice 1 no request takes a session. A new version lands by migration within 10 minutes, ahead of its first draw. *Considered:* reading them per request, a session for every public read.

**At start, they're read before the service listens,** retried for up to 60 s. If they still can't be read, the service exits 1, for its restart policy to start it again. A service that listens has its rules (revision 2026-12-28, #201).

### 3. The math

For a rule version, a play's expected value is the set prizes' value plus the jackpot's. Each term is shown before and after federal tax, and per dollar spent.

**Set prizes:** Σ over tiers and multiplier values of p(tier) × q(multiplier) × prize.
- p is from the matrix: C(5, w) C(W−5, 5−w) / C(W, 5), times 1/S with the special number or (S−1)/S without, for W whites and S specials.
- q is from `option_values`. Power Play's 10X is in play when the given advertised jackpot is at most `ten_x_max_cents`. Match 5's fixed amount replaces the multiplied one where the version says so.
- With no option bought, q is 1 at ×1. Mega Millions' 2025 multiplier is always in, at its odds, or at the ticket's own value for a ticket.
- **The prizes are the national fixed amounts,** labeled "outside California". California pays tiers 2–9 from a pool, and its values exist only on calottery.com. With the switch on, a draw shows California's payouts (slice 3), and a ticket's prize is California's (slice 4).

**The jackpot, shared:** p_J × E[ share ], where K, the number of other winning tickets, is Poisson with λ = N × p_J, for N other tickets in the draw (Abrams and Garibaldi, 2010).
- E[ C / (K + 1) ] = C (1 − e^(−λ)) / λ before tax.
- After tax, the service sums Poisson(k; λ) × net(C / (k + 1)) over k, since tax isn't linear. The sum stops when the remaining tail is under 10^(−12). With N at most 2,000,000,000, that's under 64 terms for every entered version.
- **N is the user's number, or else the estimate below.** N = 0 is no one else winning: the upper bound, for a user who asks for it. The answer says which N it used, and whether it was given or estimated (revision 2026-12-29, #201).
- **The other winners to expect** are λ. **The chance of sharing,** if the play wins, is 1 − e^(−λ). Both are in the answer (revision 2026-12-29, #201).

**The estimated sales** (revision 2026-12-29, #201): tickets = `base_tickets` × e^(`growth` × A), for A the advertised jackpot in billions of dollars.
- **One model per rule version,** the newest `fitted_to` in use. Entered first, from LottoReport's draws to December 26, 2026:

  | | Fitted to | `base_tickets` | `growth` | 8 draws in 10 fell within | Largest jackpot fitted |
  |---|---|---|---|---|---|
  | Powerball, 2021 rules | 310 draws, 2025 and 2026 | 7,700,000 | 1.766 | ×0.76 to ×1.39 | $1.8 billion |
  | Mega Millions, 2025 rules | 180 draws, since the $5 price | 4,190,000 | 1.325 | ×0.88 to ×1.17 | $980 million |

- **The other two versions have none:** with no `tickets` given, their N is 0, and the answer says so.
- **It's an estimate, and shown as one:** to three significant figures, with its low and high numbers beside it, from the two factors.
- **Past the largest jackpot fitted,** the formula goes on, up to 2,000,000,000 tickets, the parameter's own limit, and the answer names the jackpot its data ends at. Powerball's estimate meets that limit at a jackpot of about $3.15 billion, and Mega Millions' at about $4.65 billion (revision 2026-12-30, ADR 0026).
- **It's refitted once a year,** asked for by the same issue as the next year's tax (1) (revision 2027-01-01, #201), to the last two years' draws. Players respond less to the same jackpot every year (Evidence), so an old fit overstates sales.

*Considered:*
- *N = 0 as the default,* as first accepted. It overstates the return most where players look: at $1.5 billion, 87 cents a dollar after tax against an estimated 75.
- *A quadratic in the jackpot,* as Kim and Skiena fitted. It does as well on recent draws, but it needs a third number, and Powerball's dips at small jackpots.
- *Kim and Skiena's own coefficients.* They don't say whether their jackpot is the cash or the advertised one. Read as advertised, the formula gives 2 to 7 times the tickets sold at $1 billion and up.
- *Sales from the jackpot's growth between draws.* It needs each draw's cash value, which slice 3 may bring, and it can't answer for a jackpot the user types.
- *Fetching LottoReport on a schedule.* It publishes no terms, and a yearly fit doesn't need it.

**The jackpot as a curve:** the expected value per dollar over the advertised jackpot, between a given minimum and maximum, at up to 100 points.
- The set prizes' term takes one of two values: with Power Play's 10X in play, at an advertised jackpot up to `ten_x_max_cents`, and without it. Each is computed once, and each point uses the one for its jackpot, then computes the jackpot's term (revision 2026-12-28, #201). Without Power Play the two are the same.
- **N at each point** is the given `tickets`, the same at every point, or else that point's own estimate (revision 2026-12-29, #201).
- **The break-even jackpot** is the smallest at which a play returns its price, before and after tax, if one falls within the range. With estimated sales the return rises, then falls as sharing outgrows the jackpot, so bisection alone could miss it: the range is scanned in 100 even steps, and the first step that crosses is bisected to $100,000 (revision 2026-12-29, #201). With estimated tickets, the scan ends where they meet their limit: past it the jackpot grows and the tickets don't, so a return that reaches the price there, as Powerball's does before tax near $7.45 billion, comes from the limit alone (revision 2026-12-30, ADR 0026).

**Cash against annuity:** the advertised jackpot A is the annuity.
- Payment k, for k from 0 to 29, is A × (1 + g)^k / Σ_{j=0}^{29} (1 + g)^j. With g = 5%, the sum is 66.4388 and the first payment 1.505% of A. Each payment is rounded down to `annuity_round`, and what that leaves, under $30,000 in all, is added to the first (Rule 30.5 of both games) (revision 2026-12-30, #201).
- The cash value is the given `cash`, or else the annuity's present value at the given `rate`, 5% a year by default: an assumption, labeled as one, which the screen shows. A lower rate means a larger cash value, and one low enough changes the conclusion: with estimated sales, Powerball's best return after tax is 79 cents a dollar at 5%, and passes $1 from about 3.1% down (Evidence) (revision 2026-12-30, ADR 0026).
- Each is taxed in its own year (IRC §451(j)). The cash in the year it's paid, and each payment in its year, with the same other income every year. The brackets are held at the draw's tax year's (below), unindexed, which overstates later years' tax a little (revision 2027-01-01, #201).
- **The payout route compares** the cash's net against the payments' net discounted at `rate`. It gives the rate at which the two are equal (bisection on 0–30%), for 1 to 100 winners sharing. That rate is given only with a given `cash`: a computed one is the payments' worth at `rate`, so it would only return `rate` (revision 2026-12-30, ADR 0026).

**Federal tax:** T(x) = tax(I + x) − tax(I), where tax() applies the brackets to the income less the standard deduction, single or joint, and I is the other taxable income given.
- **The tax year is the draw's** (revision 2027-01-01, #201): the newest entered that isn't after the year of `on`, or of today in UTC without one. `/current` takes the draw's own day. So figures entered early change nothing until January 1, and a year that isn't entered is taxed at the last one before it. For a day before every year entered, it's the oldest.
- Every prize is taxed this way, the small ones too: they are income.
- Not modeled: itemized deductions, so no gambling losses, which only itemizing deducts, and only to 90% from 2026 (§165(d)); the alternative minimum tax; withholding, which is a prepayment, not the tax.
- No state tax: California doesn't tax California Lottery prizes (Gov. Code §8880.68). A California resident's winnings from another state's lottery are taxed by California, so the screen names California Lottery prizes alone as untaxed (revision 2026-12-31, #201).

**Limits of the data,** stated with the answers and on the screen:
- **Picks aren't uniform:** players choose some numbers more than others, so a real jackpot is shared more often than the model says. Abrams and Garibaldi note it: 70–80% of tickets are quick picks.
- **N is a guess:** no official source gives sales per draw. The estimate comes from an unofficial site's figures, and at $1 billion and up it was typically off by a factor of 1.6, either way (revision 2026-12-29, #201).
- **An advertised jackpot is an estimate,** and the final one differs. The cash value, when computed, depends on the assumed rate.
- **Reserves** take part of the jackpot's share above some sizes. They don't change the expected value of a given jackpot, only how a jackpot grows; the model takes the jackpot as given.
- **UK plays** share Powerball's jackpot from July 22, 2026. They belong in N, unseen, and the estimate leaves them out: LottoReport counts US sales.
- **California's tiers 2–9,** as above.

**Its cost on the event loop:** bounded by the contract's limits. Without pools: 100 points × at most 64 terms × 7 brackets, under 50,000 operations. The break-even's scan at most doubles it (revision 2026-12-29, #201). Measured in slice 1; over 20 ms, it moves to a thread (ADR 0008, "Python as a server").

### 4. The contract: slice 1's routes, all public

| Path | Through the gateway | Returns |
|---|---|---|
| `GET /games` | `/api/lottery/games` | Each game, with the version in force today: name, price, matrix, draw days, source, `read_on` |
| `GET /games/{game}` | `/api/lottery/games/powerball` | The version in force `on` a date (today by default): its tiers with odds and prizes, its options with their values and odds, its annuity terms, source and `read_on`, and its `first_draw` |
| `GET /games/{game}/value` | `…/value?jackpot=…` | A play's expected value, tier by tier and the jackpot, before and after tax, per dollar; the other winners to expect and the chance of sharing; with the assumptions it used (revision 2026-12-29, #201) |
| `GET /games/{game}/curve` | `…/curve?max_jackpot=…` | The expected value per dollar over the jackpot, each point with its tickets and chance of sharing, and the break-even jackpots (revision 2026-12-29, #201) |
| `GET /games/{game}/payout` | `…/payout?jackpot=…` | Cash against annuity: each payment's gross, tax and net, their present value, the cash's net, and, with a given `cash`, the rate at which they're equal (revision 2026-12-30, ADR 0026) |

The query parameters, each a declared integer, number, boolean, date or enum, within ADR 0008's rule 6:

| Parameter | Type and range | Default |
|---|---|---|
| `on` | `date` | today, in UTC |
| `jackpot` | integer dollars, 1,000,000 to 10,000,000,000: the advertised (annuity) jackpot | required where used |
| `cash` | integer dollars, 1 to 10,000,000,000, and at most `jackpot` (checked by the service: a schema can't compare two parameters) | the annuity's present value at `rate` |
| `rate` | number, 0 to 15, percent a year | 5, labeled as an assumption |
| `tickets` | integer, 0 to 2,000,000,000: the other tickets in the draw | the estimate at the jackpot (3); 0 for a version without one (revision 2026-12-29, #201) |
| `winners` | integer, 1 to 100 (`payout`) | 1 |
| `option` | `power-play` or `megaplier` | none |
| `filing` | `single` or `joint` | `single` |
| `income` | integer dollars, 0 to 10,000,000: optional, exact | 0 |
| `min_jackpot`, `max_jackpot` | integer dollars, as `jackpot`, and `min_jackpot` at most `max_jackpot` (checked by the service, as `cash`) | 20,000,000 and 2,000,000,000. A starting jackpot isn't stored: the groups change it without a rule change |
| `points` | integer, 2 to 100 | 50 |

**Each route's parameters** (revision 2026-12-28, #201):
- `/games`: none;
- `/games/{game}`: `on`;
- `/value`: `on`, `jackpot`, `cash`, `rate`, `tickets`, `option`, `filing`, `income`;
- `/curve`: `/value`'s without `jackpot` and `cash`, and with `min_jackpot`, `max_jackpot` and `points`;
- `/payout`: `on`, `jackpot`, `cash`, `rate`, `winners`, `filing`, `income`.

**What the answers name** (revision 2026-12-30, ADR 0026):
- an estimate gives the first and last dates of the draws it was fitted to (`fitted_from`, `fitted_to`), beside its low and high numbers and `fitted_jackpot_max`;
- `/curve` gives `fitted_jackpot_max` once, for the whole curve;
- every answer with a tax names the tax year it used: the draw's, as 3 has it (revision 2027-01-01, #201).

The two orders are declared on their operations by ADR 0008's `x-namuroh-at-most`, `{cash: jackpot}` on `/value` and `/payout` and `{min_jackpot: max_jackpot}` on `/curve`, so the conformance suite checks them.

- **Money is in dollars,** as JSON numbers. Expected values are fractions of a cent; prices and prizes are whole dollars.
- **Other income travels in the query,** so the screen sends it to the API but never writes it into its own address. The gateway logs no request paths. Slice 2's ADR states the rule.
- **The service never logs a query's values:** a refusal logs the parameter and the rule it broke (revision 2026-12-28, #201).
- **The contract has no nullable fields and no unions** (`oneOf`), both untried (ADR 0008, Open). The jackpot tier has no `prize` field. A break-even outside the range has no `break_even` field. A payout whose equal rate falls outside 0–30% leaves that rate's field out in the same way (revision 2026-12-28, #201).
- **The answer's sales fields** (revision 2026-12-29, #201): `tickets`; `tickets_from`, one of `given`, `estimated` or `none`; `other_winners`; and `shared_chance`. An estimate adds `tickets_low`, `tickets_high` and `fitted_jackpot_max`, left out otherwise.
- **An unknown game answers 404** with the error shape, **and so does an `on` before the game's first entered version** (revision 2026-12-28, #201). **An option the version doesn't have answers 400,** as do `cash` above `jackpot` and `min_jackpot` above `max_jackpot`. The order holds for the values in effect, defaults included: a `max_jackpot` alone below the default `min_jackpot` is refused too. **Every other path answers 401,** as ADR 0020's services do.
- **`Cache-Control: public, max-age=300`.** The answers change only with the rules and, on January 1, with the tax year, which a cached one is then at most 5 minutes behind (revision 2027-01-01, #201). An answer to a request that gives other income is `no-store`, so no cache keeps the income with the address (revision 2026-12-31, #201).
- **`PUBLIC_READS`** gains `lottery=/games,lottery=/games/*,lottery=/games/*/value,lottery=/games/*/curve,lottery=/games/*/payout`, five exact patterns. Not `lottery=/games/*/*`, which would make public any later route under a game. Slice 3 adds `lottery=/current`, and `lottery=/games/*/draws` with the past draws (revision 2026-12-31, #201).
- **No token check in slice 1,** as quake watch's first slice: nothing served needs one.

**Later slices' routes:**

| Path | Who | Slice |
|---|---|---|
| `GET /current`: each game with a current jackpot, and what a play returns at it (revision 2026-12-31, #201) | anyone | 3 |
| `GET /games/{game}/draws?since&limit`, with California's payouts | anyone | 3 |
| `GET /tickets?since&limit`, with each ticket's result and the expected value of the same play | the ticket's owner | 4 |
| `POST /tickets/powerball`, `POST /tickets/mega-millions` | signed in | 4 |
| `DELETE /tickets/{id}`, `DELETE /tickets` (all of the user's) | the ticket's owner | 4 |

- **California's current jackpot** is in `GET /current` (revision 2026-12-31, #201): the source, once, and for each game the jackpot, its cash value, the draw's date, when its sales close, when it was read ("as of"), and what a play returns at it: in all, from the jackpot, and from the smaller prizes. The function `/value` uses computes it, at `/value`'s defaults, under the rules and the tax year of the draw's day (revision 2027-01-01, #201); a test holds the two equal.
  - It's not under `/games/`, where `/games/{game}` would take the name.
  - With the switch off, or before the first good read, `games` is empty. With old data, or once stopped, it gives the last good jackpot with its "as of".
  - A game is left out while the rules in force on its draw's day have no sales model, until one is entered. A change of rules always starts that way, since there are no sales to fit yet. `/value` then counts no other tickets and says so (`tickets_from` is `none`); this answer has no such field, so its return would be too high with nothing to say it. The service logs it once.
  - Whether the stopgap has stopped isn't in the answer; it's the alarm's (6).
  - It's answered from memory, with no database session. While the service hasn't read its own table yet, it answers 503, not an empty list that caches would keep.
- **Writes:** one route per game, each with its own body. No union of bodies (`oneOf`), which ADR 0008 lists as untried. Each body holds `draw_date`, `whites` (5 distinct integers, in the version's range), `special`, and for Mega Millions `multiplier`, from the ticket, where its version assigns one. No Power Play: a ticket is checked against California's draws, and California doesn't sell it.
- **The service checks the draw:** the date is a draw day of the version in force, from that version's first draw to 400 days ahead. The numbers are within its bounds; the database checks them again.
- **The price is the version's,** with its option, never typed: the plan's "the price paid", without a free figure to check.
- **No free text in any ticket.**

### 5. California's stopgap, behind its switch, and the ticket check (slices 3 and 4)

**What it reads:** the JSON that calottery.com's own pages load (`/api/DrawGameApi/...`), which robots.txt doesn't exclude (checked 2026-12-17, #196). It never parses a page. From it: each draw's winning numbers, California's payouts per tier for each draw, the current jackpots, and California-only games, as the plan decided on 2026-12-17.

**The JSON's shape was read on 2026-12-31** (revision 2026-12-31, #201), by the stopgap's own rules: 8 requests, 5 s apart, no refusal and no block. robots.txt was read again first, and excludes nothing under `/api/`.
- One endpoint gives a game's next draw and its past ones, a page at a time: `/api/DrawGameApi/DrawGamePastDrawResults/{game}/{page}/{size}`.
- It sends no `ETag` and no `Last-Modified`, so there's never a 304.
- The next draw has the jackpot, its cash value, its date and when its sales close, in Pacific time with no zone.
- The details, and the traps, are in `feed.schema.json` and the service's README.

**Against the site's terms.** calottery.com's terms of service forbid automated use of its site for any purpose (§12, §16). The stopgap is recorded as against them, as decided on 2026-12-17, until permission or a feed is answered.

**The switch:** a setting, off by default.
- With it off, the job doesn't run, and the page falls back to the base: the hand-entered rules and the jackpot curve.
- It's switched off on the day permission is refused or a feed is granted.
- **Only production reaches calottery.com,** through `lottery-egress`, the service's own proxy, which passes on the two games' requests and nothing else (ADR 0021, "Egress"; revision 2027-01-01, #201, proposed). The job's address is a setting with no default, as quake watch's `FEED_URL`, and names the proxy everywhere. In the local stack and CI the same proxy asks `lottery-feed`, a stand-in, as quake watch's asks `quakes-feed`, and the job is switched on against it.

**How:** once a day, as a job in the service on its own pool of one session, under ADR 0021 as written, except where the stopgap's rule below is stricter.
- **At 10:00 UTC,** 2 or 3 am Pacific, after the evening's draws (revision 2026-12-31, #201). A run is due when the last 10:00 UTC is later than the last try, which is stored before the first request. So no restart, crash or failed run asks twice in a day.
- **Two games at first,** Powerball and Mega Millions, one request each: those whose rules are entered. Each other game joins when a person has entered its rules from the California Lottery Regulations (revision 2026-12-31, #201).
- **Only one instance runs it,** under `SELECT … FOR UPDATE NOWAIT` on its `feed_state` row.
- **The fetch:** Python's own `http.client` on a thread, with ADR 0021's limits: connect 5 s; a deadline of 30 s for the whole attempt, past which its connection is closed; a size cap of 256 KiB, about 20 times the largest answer the spike read; gzip; and `User-Agent: namuroh-lottery/<version> (+https://namuroh.com)`. *Considered:* httpx, four more packages, whose timeouts are also per read, not a deadline.
- **Validation, then the write.** Each answer is checked against `feed.schema.json`, then each draw against the version in force on its date: the last draw's numbers, checked even before draws are stored, and the next draw's day. Its jackpot must be at least $1 million, `/value`'s least, and its cash value at most the jackpot (revision 2026-12-31, #201). An answer that breaks either is refused whole, and nothing is written. A new matrix that no migration has entered fails here, by design.
- **The write:** in one transaction, the rows upserted by their own keys (a jackpot by `(game_id, draw_date)`), then the state row. No jackpot or draw is ever deleted. An answer the tables' own checks refuse is a failed validation too. A write that can't be made now is kept and made later, and nothing is asked meanwhile (revision 2026-12-31, #201). ADR 0021's cleanup has nothing to remove here.

**When it stops:** at the first refusal, block or failed validation, keeping the last good data and raising an alarm (6).
- **A refusal or a block:** any 4xx answer, a 403 or a 429 among them, which isn't retried, though ADR 0021 retries a 429. A challenge page, or anything else in place of the JSON, fails validation. A redirect isn't followed, and stops it as a block does (revision 2026-12-31, #201). The reason kept is the status and the answer's first line, if that's text, so the egress proxy's own 403, `egress: not allowed`, isn't taken for California's (revision 2027-01-01, #201, proposed).
- **A failed validation** stops it at the first, where ADR 0021 alarms at the third in a row.
- **It stays stopped** across restarts and deploys, until a person looks and clears it, with a command in the service, `feed-clear`. No restart is needed (revision 2026-12-31, #201).
- **A jackpot that isn't in yet isn't a failure** (revision 2026-12-31, #201): null, 0, or for a draw whose sales have closed. Nothing is written for that game, the last good row stays, and the staleness alarm covers it if it lasts.
- A network error, a timeout or a 5xx is retried within the run as ADR 0021 says, and isn't a stop. The staleness alarm covers it.

**Before the switch is first turned on in production,** what ADR 0021 asks, delivered by slice 3:
- the source's terms, robots.txt and license recorded in the service's README, with the date checked (the spike's);
- the job as above, with `feed.schema.json` and the state row;
- the alarms on staleness and on a stop (6);
- **the egress allow list** (ADR 0021, "Egress"), so only the lottery reaches calottery.com: its proxy, and the firewall's rules on the VM. Both are in place, and checked as `deploy/README.md` says ("The egress rules"), before the switch is turned on (revision 2027-01-01, #201, proposed).

**The ticket check (slice 4) uses California's draws.** California pays tiers 2–9 from the pool, so a ticket's prize is California's published payout for that tier in that draw, once the stopgap has it. One SQL statement, `insert into ticket_results … select … where not exists`, matches tickets to a draw:
- whites in common, the special number, the tier, and California's payout for it;
- the jackpot: its rank, with no amount;
- Mega Millions' multiplier from the ticket. How California's payouts carry it is read by the spike.

It runs in the job after each draw it writes. It also runs in the request that saves a ticket whose draw is already stored, filtered to that ticket. One statement, so the two can't disagree.

A corrected draw, or a payout stored after its draw, recomputes that draw's results, in the same transaction as the write. **With the switch off,** no draw arrives, and a saved ticket waits unchecked.

### 6. The alarms (slice 3; the last in slice 4)

`backup-age.sh`, hourly, runs `docker exec <lottery> python -P -m lottery feed-status`, as for quake watch (ADR 0022). It costs no session, and the answer comes from memory over the loopback listener. It prints `FEED AGE_HOURS STOPPED`, such as `on 13.4 0`; slice 4 adds `UNMATCHED` (revision 2026-12-31, #201):

| Alarm | Query | Fires when |
|---|---|---|
| `lottery_stale` | `lottery_age_hours[2h].max() > 36` | With the switch on, no run that read every game's jackpot for 36 hours (ADR 0021's limit) |
| `lottery_stopped` | `lottery_stopped[2h].max() > 0` | The stopgap stopped, at a refusal, a block or a failed validation (5) |
| `lottery_unmatched` (slice 4) | `lottery_unmatched[2h].max() > 0` for 2 hours | Tickets whose draw is stored but has no result, an hour after the draw was written |
| `lottery_silent` | `lottery_age_hours[2h].groupBy(source).absent(3d)`, pending 1 hour | No post for about 3 hours |

With the switch off it prints `off 0 0`, so the stale and stopped alarms stay quiet, and `lottery_silent` still watches the service (revision 2026-12-31, #201).

### 7. The notice

In the shell, with scripts off, in every embed, and above the numbers:

> For entertainment, educational and demonstration purposes only. This is not financial advice.

- **It says only that,** and the helpline (revision 2026-12-31, #201). The facts its first version carried stand where they apply:
  - **California's prizes:** the prize table's caption says that they come from a pool, so they differ; Power Play's checkbox, that it isn't sold there.
  - **Taxes:** under "What these numbers assume", federal income tax only, and that California doesn't tax California Lottery prizes.
  - **The lotteries:** in the same list, that the site isn't affiliated with any, and that their official rules and results control.
  - **Ticket numbers and saved choices,** not considered secure in any way: beside the tickets, from slice 4.
- **From slice 2:** a problem-gambling helpline line. Its number is read from an official source (California's own problem-gambling office, or the national line) before it's added.
- **From slice 3, with the switch on:** each value from California is shown with its source and the time it was fetched, and the prize table's caption says which figures are California's.
- **From slice 4,** beside the tickets: "Deleted tickets remain in backups for up to a year."
- **The game names** identify the games only: no logo, chart, text or styling copied from any lottery's site.

### 8. Tickets and privacy (slice 4)

- **Tickets alone are saved.** The plan's "saves games and tickets" means tickets; the calculator's settings stay off the server, and may later live in the browser's own storage.
- **Owner only, enforced in the SQL.** Every ticket query has `where namuroh_uid = :uid`, from the token alone. Another user's ticket ID answers 404, as an absent one does. IDs are integers; enumerating them finds nothing.
- **Tickets are never public, and never in the admin area.** There's no route for anyone else's tickets.
- **`Cache-Control: no-store`** on every ticket route.
- **No ticket's numbers in any log line,** and no token (ADR 0007, item 12).
- **At most 500 tickets a user,** counted in `ticket_counts` within the insert's transaction (`update … set n = n + 1 where namuroh_uid = :uid and n < 500`). No two requests can pass the cap together.
- **Deleting:** one ticket, or all of a user's. Results go with them (cascade), and the count with them.
- **Backups keep deleted tickets:** 30 days in the nightly copies, 365 in the monthly ones (ADR 0009). The screen says so, beside the tickets (revision 2026-12-31, #201).
- **Signed-in use needs the token's audience `lottery`** and the lottery's own group (ADR 0007, item 7: 403 without it), as quake watch's places will.

### 9. The places in the repository

| Place | Slice 1 | Later |
|---|---|---|
| `contracts/lottery/` | `contract.json`, `openapi.yaml` | `current`, then `draws` (3); tickets (4) |
| `services/lottery/` | the service, its `requirements.in` and lock, `gen/` with the generator's lock, the helper package `namuroh/` (ADR 0008), README with the sources, their terms and the dates read | `feed.schema.json`, and the spike's results in the README (3) |
| `migrations/_admin/044`–`047` | the two users and their grants | |
| `migrations/svc_lottery/` | games, rule versions, tiers, options, tax tables, their grants, and the rows | `feed_state` and `jackpots`, then draws and California's payouts (3); tickets, counts, results (4) |
| `.github/dependabot.yml` | docker `/services/lottery`; pip `/services/lottery` and `/services/lottery/gen` | |
| `tools/release/images.json` | `lottery`, `build_contexts: contract=contracts/lottery`, with its paths | `app` and `app-render` gain `contract-lottery` (2) |
| `tools/release/test_changed.py` | a case for the lottery's image and its paths, as quake watch's | |
| `compose.yaml`, `deploy/release/compose.yaml` | `lottery`: read-only, `cap_drop: [ALL]`, user 10001, the health check; migrate's two password files; `SERVICES` and `PUBLIC_READS` | the stopgap's switch, off, and its address; local `lottery-feed` (3) |
| `infra/vault.tf` | `db-svc-lottery-owner`, `db-svc-lottery-runtime` in `vm_secret_names`; Vault generates them (ADR 0013) | |
| `.github/workflows/ci.yaml` | a `lottery` job (test stage, database test, image, conformance), its path filter, and `ci`'s `needs` | `app`'s filter gains `contracts/lottery/` (2) |
| `tools/conformance/services/lottery.yaml` | the service under the suite | |
| `tools/conformance/suite/` | required query parameters sent on every call, and the pairs of `x-namuroh-at-most` (ADR 0008) | |
| `.github/workflows/tax-reminder.yaml`, `.github/scripts/tax_reminder.py` | | the yearly issue (1) (revision 2027-01-01, #201) |
| `tools/browser/test_app.py` | the five public reads through the gateway, as quake watch's | `/current` (3) |
| `tools/stack.sh` | starts the lottery | |
| `tools/migrate/backup_check.py` | the lottery's schema and users in the fingerprint; its runtime user's object grants, `read` on the eight tables | each later table and its grants (3, 4) |
| `tools/migrate/restore_check.py` | the restore test signs in as `SVC_LOTTERY_APP` | it writes the tables its job writes (3) |
| `deploy/deployer/drill.py`, `drill.sh`, `test_drill.py` | the drill reads the lottery's two database secrets, signs in as the copy's `SVC_LOTTERY_APP`, checks its object grants against the backup's, and that it can neither change nor lock a rule | it updates `feed_state` and adds a jackpot, rolled back (3) |
| `deploy/README.md` | the two database secrets in its table, the drill's checks, and a check after a deploy | |
| `deploy/deployer/backup-age.sh`, `infra/alerts.tf` | | `feed-status` and the alarms (3, 4) |
| The VM's egress allow list (ADR 0021) | | before the switch is first on in production (3) |
| `services/app/` | | `/lottery`, in `APP_ROUTES` and pre-rendered (2); already reserved in the pages contract |
| Keycloak | | the `lottery` client audience and group (4) |

### 10. The slices

1. **The service with hand-entered rules and the math, as public reads.**
   - The four rule versions, 2026's tax tables and the two sales models, entered by hand (revision 2026-12-29, #201);
   - `GET /games`, `/games/{game}`, `/value`, `/curve`, `/payout`, through the gateway with no token;
   - the helper package and Python's platform, as the revised ADR 0008 says;
   - the database test of the constraints and grants; the conformance suite, with its four new checks (all four built, the `5.0` check with quake watch's fix in #279: ADR 0008), and its required and paired query parameters (ADR 0008, revision 2026-12-28);
   - the drill's check; both compose files; CI.

   Done when production answers `/api/lottery/games/powerball/value?jackpot=…` and the restore drill passes with the new schema.
2. **The `/lottery` screen, with its pre-rendered shell.**
   - The notice, with the helpline line;
   - a game picker, a jackpot input with the curve, and the tiers' table;
   - the payout comparison;
   - the estimated tickets, which the user can change, with the chance of sharing beside the return; the curve drawn twice, with estimated sales and with no one sharing (revision 2026-12-29, #201);
   - other income kept out of the screen's own address (4).

   Its layout, its chart and what the screen asks for are in ADR 0026 (revision 2026-12-30, ADR 0026).
3. **California's stopgap behind its switch, with its alarms, starting with the spike of its JSON.**
   - First the spike: one request per endpoint, with the honest user agent, and robots.txt read again; its results in the service's README and ADR 0021's row;
   - then, in this order (revision 2026-12-31, #201): `feed_state` and `jackpots`; the job with `feed.schema.json`, its switch, off by default, `GET /current`, public, and `lottery-feed`; the stale, stopped and silent alarms; the egress allow list, after a spike of its own; a card for each game with a current jackpot, at the top of the screen, with what a ticket gives back at it (ADR 0026, 11); and the switch on in production, only once all of these are out;
   - after the cards: `draws` and `GET /games/{game}/draws`, public; the tables for California's payouts and its own games; today's jackpot beside the curve, and the screen's last draw, with its source and "as of".
4. **Signed-in tickets checked against California's draws.**
   - ADR 0007's check and its tests; the Keycloak audience and group;
   - `tickets`, `ticket_counts`, `ticket_results`; the ticket routes;
   - the check in the job and in the save, with California's payouts;
   - each user's spending against winnings, beside the expected value of the same plays;
   - beside the tickets, that they aren't considered secure, and how long backups keep them (7) (revision 2026-12-31, #201);
   - the unmatched alarm.
- **Later:**
  - A permitted source, if permission or a feed is granted: the switch goes off, and the new source follows ADR 0021 as any other.
  - The screen embedded in pages (ADR 0024's shape).
  - Older rule versions, once rechecked.

*Considered:* the slices as first proposed, with slice 3 holding both the draws and the tickets. Split because:
- the fetch and its alarms are one unit under ADR 0021, as quake watch's first slice was;
- the tickets bring the token check, the Keycloak client and the privacy rules, as quake watch's third slice does;
- the stopgap starts with a spike of its JSON, and the tickets need its draws.

## Revisions to other ADRs

- **ADR 0006, item 4, and ADR 0020, decision 1:** in both compose files:
  - `SERVICES` gains `lottery=lottery@http://lottery:8080`;
  - `PUBLIC_READS` gains slice 1's five patterns, and slice 3's `lottery=/current`, then `lottery=/games/*/draws` (revision 2026-12-31, #201).
- **ADR 0009:** the restore drill signs in as the copy's `SVC_LOTTERY_APP`:
  - it reads `rule_versions`, and from slice 3 updates `feed_state` and adds a jackpot within a rolled-back transaction (revision 2026-12-31, #201);
  - it's refused a write to `tiers` and to `schema_migrations`, and from slice 3 a delete of a jackpot.

  The fingerprint covers the schema with no change (`_admin/038`). As for quake watch, the first drill after the deploy needs a nightly dump taken after it.
- **ADR 0010:** the lottery calculator's 3 sessions, 2 for requests and 1 for the job, in two pools (as the Python revision says). With it, the services built cap at 10 of Phase 2's planned 12. Slice 3's job measured the two pools together: at most 3 sessions (revision 2026-12-31, #201).
- **ADR 0021:**
  - **New York's row in the terms table: considered and dropped.** Its terms' clause against automated access was left unconfirmed, with no request sent, so nothing is fetched from data.ny.gov.
  - **California's row:** the stopgap, behind its switch, off by default, recorded as against the terms (§12, §16). Its JSON's shape, and robots.txt again, were recorded by slice 3's spike, 2026-12-31.
  - **A fixed hour for a daily job,** counted from its last try (revision 2026-12-31, #201).
  - **The lottery's 36 hours:** no good fetch in 36 hours, while the switch is on.
  - **The stopgap stops at its first refusal, block or failed validation:** stricter than ADR 0021's retry of a 429 and its alarm at the third failed validation.
  - **The egress allow list comes before the switch is first turned on,** though the stopgap is the second outside source, not the third.
  - **The lottery deletes no draws.**
- **ADR 0022:** `backup-age.sh` checks the lottery's data as it does quake watch's, with the switch, the age and the stop in place of its two values, and from slice 4 the unmatched tickets (revision 2026-12-31, #201).

## Evidence

- **The platform:** the py-service spike, in the Python revisions' evidence. With Starlette on uvicorn, the asyncio pool and the request checks, it passed the conformance suite, 97 of 97 with 4 skipped, read-only and non-root.
- **The rules, read 2026-12-20,** as the research recorded:
  - the Powerball Group Rules of June 16, 2022, three copies agreeing on every key figure;
  - the M2G2 rules of 2025, agreeing with North Dakota's code, Washington's rules and Virginia's Director's Order 87;
  - the M2G2 rules effective April 21, 2020;
  - Rev. Proc. 2025-32;
  - Gov. Code §8880.68, from the Legislature's own data files.
- **Computed from those figures (not by the service, which doesn't exist yet):**
  - **The odds:** Powerball's 1 in 292,201,338 and Mega Millions' 1 in 290,472,336, from their matrices; every tier matched the rules.
  - **The set prizes:** Powerball's return $0.3199 a $2 play (the rules: 15.99% of sales), and Mega Millions' $1.1185 a $5 play at its multiplier's odds (the rules: 50% less 27.6305%).
  - **Power Play** returns $0.4997 a $1 with the 10X, and $0.4593 without; the rules give 49.969% and 45.934%.
  - **The break-even cash jackpot,** with no one sharing:

    | | Before tax | After 2026 federal tax, single, no other income |
    |---|---|---|
    | Powerball | about $491 million | about $794 million |
    | Mega Millions | about $1.13 billion | about $1.83 billion |
  - **The annuity:** 30 payments rising 5% sum to 66.4388 times the first, which is 1.505% of the jackpot. For a jackpot above about $43 million at 2026's brackets, and $44 million at 2027's, even the first payment reaches the 37% bracket (revision 2026-12-31, #201).
  - **One draw, shared:** for Powerball of December 19, 2026, an unofficial site counted 8.11 million tickets. A cash value of $26.8 million then gives λ = 0.028, a share of 0.986, and a return of about $0.21 a dollar before tax.
- **Entering a version** (2026-12-29, Oracle Free 23.26.4, through the runner with `--count-ddl`): multi-row `VALUES`, `insert … select … union all`, `INSERT ALL` and an anonymous PL/SQL block each apply as one statement, a re-run is a no-op, and every checksum holds; two statements in one file are refused. A foreign key holds within one statement. Split over a file per table, a failed later file leaves the version's `rule_versions` row without its tiers, where the cache could read it; a failed block leaves nothing. `INSERT ALL` holds its foreign key only with the parent's `INTO` first, an order Oracle doesn't document, so it isn't used.
- **Ticket sales against the jackpot** (2026-12-29, from LottoReport's tables for 2021 to 2026, and the replication package for 2010 to 2020) (revision 2026-12-29, #201):
  - **LottoReport against winner counts:** Lotto Simulation's averages, in millions of tickets a Powerball draw, against LottoReport's. The first starts in 2019, the second in August 2021.

    | Jackpot | From winner counts | LottoReport |
    |---|---|---|
    | under $100 million | 10.0 | 9.4 |
    | $100 to 200 million | 11.9 | 11.0 |
    | $200 to 500 million | 16.3 | 14.8 |
    | $500 million to $1 billion | 37.0 | 32.5 |
    | $1 billion and up | 125.5 | 126.0 |
  - **The formula, over 836 Powerball draws since August 2021:** a typical miss of a factor of 1.32, the same with a squared term added, 1.33 for a quadratic and 1.51 for a power law. Fitted to two years and tested on the next, it missed by 1.35, 1.26, 1.32 and 1.27 for 2023 to 2026. In 2023, the first year after the first $2 billion jackpot, it predicted about twice the tickets sold at $1 billion and up.
  - **Players respond less every year:** `growth`, fitted to one year of Powerball at a time, was 4.8 in 2010, 5.0 in 2015, 3.2 in 2019, 2.2 in 2022 and 1.5 in 2026.
  - **What it does to Powerball's return,** per dollar, for the computed cash value at 5%, single, no other income:

    | Advertised jackpot | Tickets | Other winners | Chance of sharing | Before tax: alone, estimated | After tax: alone, estimated |
    |---|---|---|---|---|---|
    | $500 million | 19 million | 0.06 | 6% | 0.55, 0.53 | 0.39, 0.38 |
    | $1 billion | 45 million | 0.15 | 14% | 0.93, 0.88 | 0.63, 0.60 |
    | $1.5 billion | 109 million | 0.37 | 31% | 1.32, 1.13 | 0.87, 0.75 |
    | $2 billion | 263 million | 0.90 | 59% | 1.71, 1.18 | 1.12, 0.79 |

    After tax, a play alone pays back its price from about $1.76 billion. With estimated sales it never does up to $2.04 billion, the largest jackpot so far: the best is 79 cents, near $1.9 billion. At the low end of the estimated sales, the best is 85 cents.
  - **What the rate does to that best** (revision 2026-12-30, ADR 0026): $1.17 at 2%, $1.02 at 3%, 89 cents at 4%, 79 at 5%, 75 at 5.5% and 71 at 6%. On 2026-12-30 the published cash values were 42.0% of Powerball's advertised jackpot ($61.3 of $146 million) and 41.2% of Mega Millions' ($45.3 of $110 million), which are rates of 5.5% and 5.7%.
  - **Mega Millions' return** (revision 2026-12-30, ADR 0026), at 5%, single, no other income: with estimated sales, 40 cents a dollar after tax at $1 billion and 56 at $2 billion. It never pays back, before or after tax, at any jackpot the routes take: the most is 88 cents before tax and 62 after, near $2.8 billion.
- **2027's tax tables** (revision 2026-12-31, #201), read that day in Rev. Proc. 2026-35 and in the IRS's news release IR-2026-133, which agree: every bracket starts 3.2% higher than 2026's, and the standard deductions are 3.1% higher. Every return, break-even and rate above is the same at the precision shown; a $1 billion jackpot's cash owes $1,613 less, single.
- **GitHub's scheduled workflows** (revision 2027-01-01, #201), from [its documentation](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows), read that day: "In a public repository, scheduled workflows are automatically disabled when no repository activity has occurred in 60 days"; it doesn't say what counts as activity. A run can be delayed at busy times, the start of every hour among them, and some are dropped.
- **Not established:** how far back California's past draws go; what its JSON says between a draw and the next jackpot; and whether a page of one draw, which the job asks for, is answered as the page of two the spike read (revision 2026-12-31, #201).

## Consequences

- **The calculator answers for a jackpot the user gives,** over the curve, which shows the whole answer: a play loses at any jackpot below the break-even, which is higher still once tax and sharing count. With the switch on, California's current jackpot gives a "today" figure too. With it off there is none: no permitted source gives today's jackpot, and no request for one is planned.
- **The prizes are national, and the screen says so.** A California ticket's tiers 2–9 differ, and so does its return. With the switch on, a draw shows California's payouts, and a ticket's prize is California's.
- **The stopgap is against calottery.com's terms** (§12, §16), as decided on 2026-12-17. It stops at the first refusal, block or failed validation, and is switched off on the day permission is refused or a feed is granted. The page then falls back to the base, and stays whole.
- **Draws, and so the ticket check, depend on the stopgap.** With New York dropped, no other source gives draws: with the switch off, saved tickets wait unchecked.
- **Each rule change is a migration someone writes before the change's first draw.** A draw no version covers fails validation and stops the stopgap, which raises the alarm.
- **The sales models need a refit every year,** which the same issue as the tax tables' asks for (revision 2027-01-01, #201): LottoReport's tables read by hand, fitted by the script in `spikes/lottery-sales/`, and entered by migration. If the site stops, the last fit stays, with its dates shown (revision 2026-12-29, #201).
- **The tax tables need a migration every year,** once the IRS publishes the next year's brackets. It can be deployed at once, and applies from January 1. If it's late, the service goes on with the newest year entered, and says which (revision 2027-01-01, #201).
- **The reminder can fail quietly** (revision 2027-01-01, #201): it's off after 60 days with no activity in the repository, and it opens nothing when the next year's tax was already entered before mid-November, so the refit then has no reminder.
- **The lottery is the first service to keep personal records others shouldn't see,** beside whoami's notes. Its rules (owner-only SQL, 404, no-store, no logs, deletion, the backups' year) are the pattern for accounts.
- **The schema's composite keys** carry each version's bounds into every draw and ticket: six columns more a row, so a check constraint can test them.

## Open

- **Whether California's published payouts feed the expected value.** Until then, it uses the national amounts.
- **The stopgap's stored data once the switch is off for good:** whether its rows, and the ticket results drawn from them, are kept or removed.
- **Permission or a feed from California** (the plan's correct fix): on the day permission is refused or a feed is granted, the switch goes off.
- **LottoReport's consent:** it states no terms. The service stores only numbers fitted to its figures, and credits it; whether to ask as well is open (revision 2026-12-29, #201).
- **Older rule versions:** Powerball before 2015-10-07, Mega Millions from 2013-10-22, once their figures are checked.
- **Removing a user's tickets when the user's account is removed** (Stage 5's accounts).
