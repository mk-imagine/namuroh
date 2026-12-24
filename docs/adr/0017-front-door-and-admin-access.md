# ADR 0017: Production's front door and admin access

**Status:** Accepted (2026-12-14). Proposed the same day. **Revised 2026-12-14** (proposed and accepted the same day): the proxy built and tested (#35, #36). **Revised 2026-12-14** (proposed and accepted the same day): WireGuard built on the VM, and public SSH closed again (#126). **Revised 2026-12-15** (proposed and accepted the same day): Keycloak's admin console is an admin-only tool (#141). **Revised 2026-12-18** (proposed and accepted the same day): the namuroh realm locks an account for a while after repeated failed sign-ins, never for good. **Revised 2026-12-23 by ADR 0018:** the proxy compresses nothing, hands each upstream the browser's own `Accept-Encoding`, and adds the `Vary: Accept-Encoding` Keycloak leaves off its gzipped theme files (#259).
**Spike:** none yet. The reverse proxy is built and tested with #35 and #36; the network is in `infra/` (#89); WireGuard is set up on the VM (#126).

## Context

Production's VM (ADR 0001, #89) needs two ways in: one for everyone, over the web, and one for the people who run it. Everything else stays closed. Before this, three things were open:
- which reverse proxy terminates TLS in front of the gateway and Keycloak (#35), getting its certificates from Let's Encrypt alone (ADR 0014);
- where rate limiting lives (#36). The gateway sees only the proxy's address, so per-client limits need the client's real address, which only the proxy has;
- how admins reach the VM. The deployer pulls releases (ADR 0011), so nothing but people needs inbound access, and rarely.

## Decision

**The internet reaches only the reverse proxy,** on TCP 80 and 443, and WireGuard's UDP port (below). The security list opens nothing else (`infra/network.tf`).

**The reverse proxy is Caddy** (decided 2026-12-14), built into an image of our own with its rate-limit plugin.
- It gets and renews its certificates itself, from Let's Encrypt alone, matching the CAA record (ADR 0014).
- It serves `namuroh.com` (the gateway) and `auth.namuroh.com` (Keycloak), redirects `www` and plain HTTP, and sends HSTS.
- **It compresses nothing** (revision 2026-12-23, ADR 0018, #259). The app's server and the gateway compress what is the same for every visitor, and Keycloak gzips its own theme files. Caddy passes each upstream the browser's own `Accept-Encoding` (`compression off`), so it never unzips an answer on the way through, and adds `Vary: Accept-Encoding` to Keycloak's `/resources/*`, which Keycloak leaves out.
- Its config is a file in the repository, not labels read from Docker, so the internet-facing container never holds the Docker socket, which amounts to root on the VM (ADR 0013's reasoning).
- **Why not the others:**
  - **Traefik** builds its routes from Docker labels, which pays off when public hostnames come and go. Here only two hostnames face the internet, and new services go behind the gateway, not the proxy. Its Docker provider needs the socket.
  - **HAProxy** has the strongest built-in rate limiting, but getting and renewing certificates needs a separate ACME client and a reload hook.
  - **nginx** has built-in rate limiting too, with the same separate ACME client.

**Rate limiting lives at the proxy** (decided 2026-12-14), per client address, which only the proxy sees: tight limits on `/login` and `/callback`, looser ones on everything else. The gateway stays as it is.

**The namuroh realm locks an account for a while after repeated failed sign-ins, and never for good** (decided 2026-12-18). Caddy's limit is per address: an attacker with many addresses gets past it, and guesses one account's password as fast as the addresses allow. Keycloak's brute-force detection counts per account, whatever the address, so the two together bound guessing both ways: Caddy bounds what one address can try, across every account; the lockout bounds what every address together can try against one account.
- **The values** (Keycloak 26.8; the realm file names each one, so keycloak-config owns them all, and `realm_drift.py` fails if one is missing, if the lockout is permanent, or if the wait can pass 15 minutes):

  | Setting | Value | Why |
  |---|---|---|
  | `bruteForceProtected` | `true` | On |
  | `permanentLockout` | `false` | Below |
  | `maxTemporaryLockouts` | `0` | Used only with a permanent lockout; named so it can't be set by hand |
  | `bruteForceStrategy` | `MULTIPLE` | Keycloak's default, as in the master realm: the wait is `waitIncrementSeconds` × (failures ÷ `failureFactor`, rounded down) |
  | `failureFactor` | `10` | The first lockout at the 10th failure in a row; from then, every further failure locks again. A person's own typos stay well under 10. The master realm keeps Keycloak's 30 |
  | `waitIncrementSeconds` | `60` | A first lockout of a minute, growing by a minute every 10 failures |
  | `maxFailureWaitSeconds` | `900` | The cap, 15 minutes, reached at 150 failures |
  | `maxDeltaTimeSeconds` | `43200` | Failures are forgotten after 12 hours without one; a successful sign-in forgets them at once |
  | `quickLoginCheckMilliSeconds`, `minimumQuickLoginWaitSeconds` | `1000`, `60` | Two failures less than a second apart lock for a minute, even before the 10th: guesses sent in parallel lock the account at once |

  So an attacker, from any number of addresses, gets 10 guesses before the first lockout and, after that, one guess per lockout. The waits grow to the cap in about 17.5 hours of steady guessing (150 guesses in all); from then on it's one guess every 15 minutes, about 100 a day, for as long as the attack goes on.
- **Only `failureFactor` differs from the master realm,** which names only `bruteForceProtected` and keeps Keycloak's defaults. 10 rather than 30 gives an attacker a third as many guesses before the first lockout, and reaches the cap in about a third of the time (150 failures, not 450); a person who keeps getting their password wrong is locked sooner, for a minute. Locking an account on purpose is just as easy either way (below).
- **Why never for good.** With a permanent lockout, Keycloak disables the account until an admin enables it again. Anyone who knows a username could then lock its owner out by failing on purpose, the owner's own account included, and keep it locked with a handful of requests each time it's unlocked. A temporary lockout ends by itself; the realm needs no admin to recover.
- **The cost: anyone can keep an account locked.** The lockout counts failures, not who made them, so an attacker can lock any account whose username they know: 10 failures, or 2 less than a second apart, then one more each time a lockout ends. Each lockout lasts at most 15 minutes, but an attack can repeat it for as long as it lasts. What stays open meanwhile: sessions already signed in, and their refresh tokens, keep working; the admin console is in the master realm, whose lockout is its own; and an admin can unlock the account at once (`deploy/README.md`, "Unlocking a locked account"), though the attacker can lock it again. That is accepted over unlimited guessing. If it happens, Caddy's per-address limit slows it from any one address, and the answer is to block the addresses.
- **What a client sees.** Locked, Keycloak doesn't check the password, nor count the try, and answers as for a wrong password: `400 invalid_grant`, "Invalid user credentials", at the token endpoint, and "Invalid username or password." on the sign-in form. A client can't tell a locked account from a wrong password, so a guess during a lockout learns nothing.
- **Alternatives:** Keycloak's defaults, as in the master realm (30 failures before the first lockout); the linear strategy, which grows the wait by a minute at every failure past 10, reaching the cap in 24 failures, but locks a person who mistypes after a lockout for longer; a permanent lockout after some temporary ones (`maxTemporaryLockouts`), refused for the reason above.

**Admins come in over WireGuard** (decided 2026-12-14), as on namurim: one UDP port, then SSH to the VM's tunnel address.
- **No public SSH.** Port 22 opens only while setting up WireGuard, or for break-glass access, and only from one address (`allow_public_ssh`, `ssh_source_cidr`). Then it closes again.
- **Admin-only tools are reached over WireGuard,** never through the proxy or a public port.
- **Keycloak's admin console is an admin-only tool** (decided 2026-12-15, #141). Caddy passes to Keycloak only `/realms/namuroh/*`, `/resources/*`, `/.well-known/*`, and answers `/robots.txt` itself, disallowing every crawler; everything else, the admin console, admin API and master realm among them, answers 404. Keycloak publishes its port on the VM's loopback alone (`127.0.0.1:8081`), and its console address and the master realm's `frontendUrl` are `http://localhost:8081`, reached with `ssh -L 8081:127.0.0.1:8081 namuroh` over WireGuard. The master realm has brute-force protection on.
- **Alternatives:** OCI Bastion opens no port at all, but every session goes through the console or CLI; SSH from one address breaks when that address changes, and leaves SSH open to it.
- **As built** (revision 2026-12-14, #126), by the scripts in `infra/host/` and `infra/client/` (runbook: `infra/README.md`, "Admin access"):
  - **The tunnel is `10.89.0.0/24`** (decided 2026-12-14): the VM at `.1`, admin devices from `.2`. It stays clear of namurim's `10.88.0.0/24`, the VCN's `10.44.0.0/16` and Docker's `172.17.0.0/16`. Each device has its own key pair and a preshared key, both made on the admin's Mac.
  - **sshd as on namurim** (decided 2026-12-14): key-only logins, no root login, no X11, and post-quantum hybrid key exchange only (`mlkem768x25519-sha256`, `sntrup761x25519-sha512`).
  - **The VM's own firewall keeps port 22 open** (decided 2026-12-14), as on namurim: only the security list closes it, so break-glass access needs only `allow_public_ssh`.
  - **Production's tunnel on the Mac is its own, used only while administering production** (decided 2026-12-14). WireGuard's Mac app runs one tunnel at a time: activating one deactivates the other and turns off its On-Demand. So the `namuroh` tunnel has On-Demand off, and switching back means turning namurim's On-Demand on again. The other option, one tunnel holding both servers, keeps both up, but ties namurim's setup on the Mac to production's and needs a new peer on namurim.

## Consequences

- **Two things on the VM face the internet:** Caddy, on ports 80 and 443, and WireGuard, on its UDP port.
- **WireGuard's keys** are another secret per admin device, kept as on namurim.
- **The Mac is never on both tunnels at once.** Reaching production means switching away from namurim's tunnel, and back afterward by hand. Remote Control sessions on namurim don't need the tunnel, so only SSH to namurim waits.
- **A rebuilt VM has new host keys and a new WireGuard key.** Its host key comes from the console's capture of the serial console, never from a first connection, and each device's tunnel is made again.
- **Caddy's certificates** live on the data volume, so a rebuilt VM keeps them, and Let's Encrypt's rate limits don't bite.
- **Caddy's rate-limit plugin** means our own image (built with xcaddy). Dependabot follows Caddy's image, and the plugin moves with it.
- **A dashboard for admins through the website** is shelved. It would be another service behind the gateway and its sign-in, decided when it comes.

## Evidence

Built in `services/proxy/` (Caddy 2.11.9 with caddy-ratelimit, pinned by commit), and checked by the browser test against the local stack over HTTPS, 2026-12-14:

| Check | Result |
|---|---|
| Plain HTTP, and `www`, to the gateway's name | Permanent redirects to `https://` and the bare name |
| HSTS | On the gateway's answers and Keycloak's |
| The session cookie | `__Host-` prefix, `Secure`, `HttpOnly`, `SameSite=Lax` |
| Keycloak's issuer, through Caddy | `https://auth.namuroh.test/realms/namuroh` |
| Sign-in, notes, sign-out, back-channel logout, a restart | All as before, over HTTPS |
| 25 sign-in requests from one client | No more than 20 let through, the rest refused with 429 |
| Two clients at once, 15 sign-in requests each | None refused: the limit is per address, not global |
| The Caddyfile in `acme` and `local` modes | Both valid |

**The limits' values** (revision 2026-12-14): `/login` and `/callback`, and Keycloak's password form, 20 a minute per address; everything else on the gateway's name, 600 a minute per address. Keycloak's token endpoint isn't limited: every refresh and token exchange comes from the gateway, one address for every user.

**The local stack runs behind Caddy too** (revision 2026-12-14), over HTTPS with Caddy's own CA, under `namuroh.test` and `auth.namuroh.test`. Inside the stack's network those names point at Caddy, so the issuer, the cookie and the limits are tested as production runs them. The gateway trusts the local CA through `EXTRA_CA_FILE`, which production leaves unset. Only the CA's root certificate is shared with it, never Caddy's data volume, which holds the CA's private key.

**WireGuard on the VM** (revision 2026-12-14, #126), set up and checked on production's VM, 2026-12-14:

| Check | Result |
|---|---|
| The host key on first contact | Matched the ED25519 key cloud-init printed to the serial console at first boot (the console's console history), with strict checking against that key alone |
| Opening and closing public SSH | Each was one plan with one change to the security list: TCP 22 from one `/32` added, then removed |
| A fresh login after `base.sh` | Key exchange `mlkem768x25519-sha256`. A client offering only `curve25519-sha256` was refused |
| SSH through the tunnel | From `10.89.0.2` to `10.89.0.1`, the host key checked under its alias |
| Public port 22, once closed | Timed out |
| A reboot, onto the new kernel | The tunnel, SSH, the firewall rule and sshd's settings came back by themselves, in about 30 s |
| Both host scripts run again | Nothing changed: one firewall rule, the same server key, one peer |
| rpcbind | Removed: nothing listens on port 111 |
| WireGuard's Mac app with two tunnels | Activating a tunnel deactivates the active one and turns off its On-Demand (`TunnelsManager.swift`, `startActivation`, in WireGuard's Apple source, read 2026-12-14) |

**The namuroh realm's lockout** (revision 2026-12-18), checked by `services/keycloak/test.sh` (`lockout_check.py`) against Keycloak 26.8.3, straight at Keycloak rather than through Caddy, whose sign-in limit the browser test uses up (#213), with the realm file's own values, 2026-12-18 (about 140 s of the test):

| Check | Result |
|---|---|
| The live realm, after keycloak-config | Has the file's 10 brute-force settings |
| 10 wrong passwords, 1.5 s apart | The account is locked, with 10 failures |
| The right password while locked | Refused with a wrong one's answer: `400 invalid_grant`, "Invalid user credentials", at the token endpoint; "Invalid username or password." on the form. Not counted |
| A refresh token from before the lockout | Still works |
| The right password after the first lockout's minute | Signs in, and clears the failures |
| Keycloak restarted while locked | Still locked: Keycloak 26.8 keeps failures in its database |
| `kcadm.sh delete attack-detection/brute-force/users/<id>` | Unlocks; the right password works at once |
| `bruteForceProtected` removed from both realm files | `realm_drift.py` fails, and so does `test.sh`: the live realm's setting is off, and 10 wrong passwords lock nothing |
| `permanentLockout: true` in both realm files | `realm_drift.py` fails, and so does `test.sh`: Keycloak disables the account at the 10th failure, so a refresh token from before stops working too, the right password is refused after the wait, and clearing the failures (the runbook's unlock) doesn't bring it back |

## Open

- **#35 and #36, built and tested.** *Done (revision 2026-12-14):* see Evidence.
- **The VM's own setup,** scripted as namurim's host scripts are (#126). *WireGuard done (revision 2026-12-14):* see Evidence. Still to come: Docker on the data volume, and the firewall rule that keeps containers off the metadata endpoint (ADR 0013).
