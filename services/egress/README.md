# egress

A service's way to its one outside source (ADR 0021, "Egress"): Caddy's stock image with a short config. Each service that fetches outside data has one of these to itself, named for it, on a network the two share with nothing else, and asks it in place of the source:

| In the compose files | Who may ask it | What it may ask for |
|---|---|---|
| `quakes-egress` | `quakes` | USGS's day feed, `earthquake.usgs.gov/earthquakes/feed/v1.0/summary/2.5_day.geojson` |
| `lottery-egress` | `lottery` | The California Lottery's JSON for the two games whose rules are entered, on `www.calottery.com` |

- **A GET of a listed path goes to the one host,** over HTTPS, its certificate checked against the host's name. What comes back goes to the service as it came: a refusal, a redirect, `Last-Modified` and gzip among them.
- **Anything else gets a 403,** `egress: not allowed`, and never leaves the VM. The lottery's job keeps a refusal's first line in the reason it stopped, so this one isn't taken for the source's.
- **The source down, slow, or with another's certificate** is a 502 or a 504, which each service tries again as ADR 0021 says.
- It holds no secret, keeps no state and publishes no port. It logs only its own failures.

The firewall on the VM lets these proxies and the front door reach port 443, and no other service (`infra/host/metadata-block.sh`).

## Configuration

| Variable | Holds |
|---|---|
| `UPSTREAM` | The source's host |
| `PATHS` | The paths it may be asked for, each whole, a space between them |
| `SCHEME` | `https` unless set. The local stack sets `http`, for its stand-ins |

A missing `UPSTREAM` or `PATHS` stops it at its start.

**In the local stack** the same image stands in front of the stand-in feeds, on networks with no way out, so nothing local can reach a real source. Each service's `FEED_URL` and each proxy's `PATHS` are production's own, and `deploy/deployer/hardening.py` (CI) fails a difference. So a path that doesn't match shows there first. Only `UPSTREAM` and `SCHEME` differ.

## Adding a source

1. In both compose files: a service `X-egress` from this image, with `UPSTREAM` and `PATHS`, on the networks `X-out` and `exit`; the network `X-out`, internal; the service `X` on `default` and `X-out`, its address `http://X-egress:8080/…`.
2. In `deploy/deployer/hardening.py`, `X-egress` in `WAYS_OUT`, with the reason.
3. What ADR 0021 asks of every source: its terms, robots.txt and license, recorded before the first fetch.

The firewall's rules and the image stay as they are.
