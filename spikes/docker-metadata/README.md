# Spike: keeping containers off the metadata endpoint under rootful Docker (#126)

**Status:** Planned and run 2026-12-14 (07:55–08:05 UTC), on production's VM. Questions 1 to 6 pass; 4 was checked from the user-defined network only. 7 passes with a changed unit: the drafted unit, which runs after Docker, left containers about 1 s at boot; a unit that runs before Docker left none. Open: whether Docker should start when that unit fails.
**Issue:** #126, the VM's setup, for ADR 0013. Its answer decides whether the setup script installs the rule and its unit as tried here.

## The question

ADR 0013 makes production's Docker rootful. It cuts every container off from the metadata endpoint (`169.254.169.254`) with a firewall rule in Docker's `DOCKER-USER` chain: any process that reaches the endpoint can act as the VM, and read every secret the VM may read. The secrets spike (#78) showed that on namurim, and blocked it with a rule on rootless Docker's user. Under rootful Docker, containers' traffic is forwarded from Docker's networks, not sent by one user, so the rule goes in `DOCKER-USER` instead. ADR 0013 marks that rule as not tested yet.

Two things must keep working:
- **DNS.** The endpoint's address is also OCI's VCN resolver, on port 53.
- **The deployer's Vault reads.** The deployer runs Oracle's CLI in a container on the host's network (ADR 0013). Such a container sends from the host's own network stack, so its traffic passes `OUTPUT`, not `FORWARD`, and `DOCKER-USER` never sees it.

The rules tried, in this order:

```sh
iptables -I DOCKER-USER 1 -d 169.254.169.254/32 -p udp --dport 53 -j RETURN
iptables -I DOCKER-USER 2 -d 169.254.169.254/32 -p tcp --dport 53 -j RETURN
iptables -I DOCKER-USER 3 -d 169.254.0.0/16 -j REJECT
```

The first two let DNS through to the VCN resolver. The third refuses the rest of the link-local range, the endpoint's port 80 included. A systemd unit, `namuroh-metadata-block.service`, inserts them again after Docker starts (run 2 moved it before Docker; see Results). Nothing is saved to `/etc/iptables/rules.v4`, which stays as `base.sh` left it.

What ADR 0013 assumes, and this spike checks:

1. **Containers reach the endpoint by default** under rootful Docker, on the default bridge and on a user-defined network, as they did under namurim's rootless Docker.
2. **The rule cuts them off,** on both networks.
3. **DNS still works** from both networks, through the VCN resolver.
4. **The internet still works** from both networks.
5. **The host still reaches the endpoint,** and so does a container on the host's network.
6. **The rule survives `systemctl restart docker`.**
7. **The rule survives a reboot,** put back by the unit. Also: whether a container started at boot can reach the endpoint before the unit runs.

Also recorded, since the rule depends on them: Ubuntu's codename, the kernel, iptables' version and backend, and Docker's version and firewall backend. ADR 0013 keeps production on Docker's iptables backend, because its nftables backend has no `DOCKER-USER`.

## Pass

Questions 2 to 6 pass, and 7's reboot leaves the rule as it was. Then the setup script (#126) installs the rule and the unit as tried, and the results go into ADR 0013's Evidence. If any fails, the results go back to ADR 0013 before anything relies on the rule.

Question 1 must show containers reaching the endpoint, or the later checks prove nothing. A window after boot (7) is recorded with its length, for ADR 0013.

## Where it runs

On production's VM, in the `namuroh` tenancy: Ubuntu, aarch64, reached over WireGuard (`ssh namuroh`, ADR 0017), as `ubuntu` with `sudo`. Docker isn't installed there yet; step 1 installs it.
- **No secret is read.** Containers read the instance's OCID and nothing else, and the results don't record it.
- **Nothing outside the VM changes:** no Terraform, no console, no security list.
- **IMDSv2 only** (`infra/compute.tf`): every read sends Oracle's header, `Authorization: Bearer Oracle`, to a path under `/opc/v2/`. Without it the endpoint answers 401 (ADR 0011).
- **The probe image is busybox,** as in the deployer's own metadata check (`deploy/deployer/deployer.sh`): `nc` for connects, `wget` for reads, `nslookup` for DNS.

Not in this spike: reading Vault itself (the secrets spike did, #78); Docker's data on the `/data` volume (the setup script, #126); IPv6. The VM has no global IPv6 address, the VCN has none (`infra/network.tf`), and Docker's networks are IPv4-only, so `ip6tables` wasn't tested.

## Steps

0. **Baseline.**
   - Save `iptables-save` to a file for step 7, and a checksum of `/etc/iptables/rules.v4`.
   - Record `iptables -V` (its backend, `nf_tables` or `legacy`), `uname -r` and the Ubuntu codename.
   - The host reads the endpoint: `curl -s -o /dev/null -w '%{http_code}' -H 'Authorization: Bearer Oracle' http://169.254.169.254/opc/v2/instance/`. Expect 200.
1. **Docker, rootful,** from Docker's apt repository for that codename. Record `docker version`, the Firewall Backend in `docker info` (expect `iptables`), and `iptables -S DOCKER-USER` as Docker leaves it.
2. **Before the rule.** Make a user-defined network, `spike-net`. From a container on the default bridge, and from one on `spike-net`:
   - the deployer's check, a bare TCP connect: `nc -z -w 3 169.254.169.254 80`. Expect it to connect;
   - a read of `/opc/v2/instance/id` with Oracle's header. Expect the instance's OCID;
   - the nameserver in the container's `/etc/resolv.conf`.
3. **The rule.** The three commands above, by hand. `iptables -S DOCKER-USER` shows them first, in that order.
4. **After the rule.**
   - From a container on each network: the TCP connect and the read both fail. Record how: refused, or timed out.
   - From a container on each network: a public name resolves, and a TCP connect to `ghcr.io:443` succeeds.
   - From a container on the host's network (`docker run --rm --network host`): the TCP connect succeeds.
   - From the host itself: the read returns 200.
5. **A Docker restart.**
   - With the rules inserted by hand and no unit: `systemctl restart docker`, then `iptables -S DOCKER-USER`. Record whether the rules survived on their own.
   - Then install and enable the unit, and restart Docker again: the three rules, once each, still first. Step 4's checks from both networks pass again.
6. **A reboot with the unit.**
   - Before rebooting, start a probe container on `spike-net` with `--restart always`. It tries the endpoint's port 80 every 0.2 s from the moment it starts, and logs each try with a timestamp.
   - `systemctl reboot`. After boot: the unit is active, and the journal shows when it ran against `docker.service`. The three rules, once each, first. All of step 4's checks again.
   - The probe's log: any try that connected before the unit finished is the window after boot. Record its length.
7. **Tidy up.** Remove the probe container and `spike-net`. Disable and delete the unit, then `systemctl daemon-reload`. Delete the three rules. Run `iptables-save` again, and diff it against step 0's, ignoring counters: expect only Docker's own chains and rules. `rules.v4`'s checksum matches step 0's. Docker stays installed, for the setup script (#126).

## Results

Run 2026-12-14, 07:55–08:05 UTC, on production's VM. Each probe's exit code is given: 0 for success, 1 for failure.

| Check | Result |
|---|---|
| 0. Ubuntu, kernel, iptables | Ubuntu 26.04.1 LTS (`resolute`), kernel `7.0.0-1017-oracle`, iptables v1.8.11 (`nf_tables`). No global IPv6 address |
| 0. The host's resolver | systemd-resolved at `127.0.0.53`, with `169.254.169.254` upstream |
| 0. The image's saved rules | netfilter-persistent is enabled, with `rules.v4` and `rules.v6`. It runs before `network-pre.target`, and its restore replaces the whole filter table |
| 0. The host reads the endpoint (expect 200) | **200** |
| 1. Docker's version, and its Firewall Backend (expect `iptables`) | **`iptables`.** Server 29.10.2, Compose v5.8.1, overlayfs, cgroup v2 |
| 1. Docker's apt repository | Has `resolute` for arm64. Key fingerprint `9DC858229FC7DD38854AE2D88D81803C0EBFCD88`, in a deb822 `/etc/apt/sources.list.d/docker.sources` with `Signed-By: /etc/apt/keyrings/docker.asc`. Packages: `docker-ce`, `docker-ce-cli`, `containerd.io`, `docker-buildx-plugin`, `docker-compose-plugin` |
| 1. `DOCKER-USER` as Docker leaves it | **Empty.** `FORWARD` (policy `DROP`) jumps to `DOCKER-USER`, then to `DOCKER-FORWARD`, then reaches the image's own `REJECT` (`icmp-host-prohibited`) |
| 2. Default bridge, before the rule | **Connects:** `nc` 0 |
| 2. `spike-net`, before the rule | **Connects and reads:** `nc` 0, and `wget` with Oracle's header printed an OCID |
| 2. The nameserver in each container's `resolv.conf` | Default bridge: `169.254.169.254`, the VCN resolver itself. `spike-net`: `127.0.0.11`, Docker's embedded resolver |
| 3. The three rules first in `DOCKER-USER`, in order | **As drafted** (below) |
| 4. Default bridge, after the rule | **Cut off:** `nc` 1 |
| 4. `spike-net`, after the rule | **Cut off:** `nc` 1, and `wget` 1 with "Connection refused" |
| 4. DNS from both networks | **Works:** `nslookup ghcr.io` 0 from both. With the REJECT alone and no RETURN rules, the default bridge's failed (1), and `spike-net`'s still worked (0) |
| 4. The internet | **Works** from `spike-net`: `nc` to `ghcr.io:443`, 0. Not checked from the default bridge |
| 4. A container on the host's network | **Reaches it:** `nc` 0 |
| 4. The host reads the endpoint (expect 200) | **200** |
| 5. A Docker restart, rules added by hand, no unit | **The rules survived on their own:** the same three, first. `nc` 1 from both networks |
| 5. A Docker restart with the unit | With run 2's unit (below): nothing added twice, and the probe never connected |
| 6. A reboot with the drafted unit (`After=docker.service`, `PartOf=docker.service`, `WantedBy=docker.service`) | **One set of rules** afterward, and all of step 4's checks passed |
| 6. The window after boot | **About 1 s.** dockerd restarted the probe at 07:57:33.57 UTC, and the unit finished at 07:57:34.59. The probe connected 5 times in between, then no more |
| 7. Tidy up | See Cleanup |

`iptables -S DOCKER-USER` after step 3:

```
-A DOCKER-USER -d 169.254.169.254/32 -p udp -m udp --dport 53 -j RETURN
-A DOCKER-USER -d 169.254.169.254/32 -p tcp -m tcp --dport 53 -j RETURN
-A DOCKER-USER -d 169.254.0.0/16 -j REJECT --reject-with icmp-port-unreachable
```

### Run 2: the unit before Docker

The drafted unit left a window at boot. Run 2 tried a unit that runs before Docker and makes the chain itself:

```ini
[Unit]
After=netfilter-persistent.service
Before=docker.service
PartOf=docker.service
[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=-/usr/sbin/iptables -N DOCKER-USER
ExecStart=/bin/sh -c 'iptables -C DOCKER-USER -d 169.254.0.0/16 -j REJECT 2>/dev/null || { iptables -I DOCKER-USER 1 -d 169.254.169.254/32 -p udp --dport 53 -j RETURN && iptables -I DOCKER-USER 2 -d 169.254.169.254/32 -p tcp --dport 53 -j RETURN && iptables -I DOCKER-USER 3 -d 169.254.0.0/16 -j REJECT; }'
ExecStart=/bin/sh -c 'iptables -C FORWARD -j DOCKER-USER 2>/dev/null || iptables -I FORWARD 1 -j DOCKER-USER'
[Install]
WantedBy=docker.service
```

`After=netfilter-persistent.service` matters: netfilter-persistent's restore replaces the whole filter table, so it would wipe a chain made before it.

The reboot, in order:
- 08:03:46.03 UTC: netfilter-persistent done.
- 08:03:46.72: the unit.
- 08:03:50.47: dockerd restarted the probe, 3.75 s after the unit.
- 08:03:51.27: dockerd's API listening.

| Check | Result |
|---|---|
| The window after boot | **None:** the probe never connected |
| The rules after the reboot | **One set,** and one `FORWARD` jump to `DOCKER-USER`, still first. dockerd kept the existing jump and the chain's rules, and added neither twice |
| Step 4's checks | **All passed:** `nc` 1 from the default bridge and 1 from `spike-net`, `wget` 1; `nslookup` 0 from both; `ghcr.io:443` 0; the host's network 0; the host 200 |
| A Docker restart | `PartOf` ran the unit again, before dockerd. Its check added nothing twice, and the probe never connected |
| If the unit fails | **Not tested.** With `WantedBy=`, Docker starts anyway, with no rule. `RequiredBy=docker.service`, with `Before=`, would keep Docker down instead |

### Findings

1. **The rule cuts containers off under rootful Docker, and leaves the host alone.** Before it, containers on the default bridge and on a user-defined network reached the endpoint, and one read the instance's OCID. After it, both were cut off, and `wget` reported "Connection refused", not a timeout. The host still read the endpoint, and a container on the host's network still reached it, as the deployer's Vault reader needs.
2. **The RETURN rules are needed, for the default bridge.** A container there names the VCN resolver itself in `resolv.conf`, so its DNS crosses `DOCKER-USER`, and the REJECT alone broke it. On a user-defined network, Docker's embedded resolver at `127.0.0.11` forwards from the host's namespace, so DNS worked even under the REJECT alone. The RETURN rules stay.
3. **Docker keeps `DOCKER-USER` across its own restarts.** Rules added by hand survived `systemctl restart docker`. At start, dockerd keeps an existing chain, its rules and its `FORWARD` jump, and adds none of them twice. A reboot is what loses them, and netfilter-persistent's restore replaces the whole filter table.
4. **A unit after Docker leaves a window at every boot.** dockerd restarted the probe, which has a restart policy, before its API listened (run 2), and the drafted unit, ordered after Docker, ran about 1 s after the probe. The probe connected 5 times in that second.
5. **A unit before Docker closes the window.** Ordered after netfilter-persistent and before Docker, it makes `DOCKER-USER` and the `FORWARD` jump itself, and Docker keeps both. Its rules were in 3.75 s before the probe restarted, and the probe never connected, at boot or across a Docker restart.
6. **What the setup script (#126) takes from this:** Docker from Docker's apt repository, which has `resolute` for arm64, with its key's fingerprint checked; the three rules as drafted; run 2's unit; nothing saved to `rules.v4`.
7. **Open: fail open or fail closed.** With `WantedBy=docker.service`, Docker starts even if the unit fails, and containers with a restart policy run with no rule. The deployer's check refuses the next deploy, but doesn't stop those containers. `RequiredBy=docker.service`, with `Before=`, would keep Docker down instead. Not tested, and not decided yet.

### Cleanup

- Removed: the probe container, the unit, `spike-net` and the baseline file.
- `DOCKER-USER` flushed and Docker restarted: the chain is left empty, as Docker made it.
- `iptables-save` against step 0's, leaving out counters, comments and lines naming `DOCKER`: what's left is Docker's too, an empty `*raw` table and `docker0`'s `MASQUERADE` rule in `*nat`.
- `rules.v4`'s checksum: not in the results.
- Docker stays installed, for the setup script (#126). Its only image is busybox.
