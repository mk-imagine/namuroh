# Spike: keeping containers off the metadata endpoint under rootful Docker (#126)

**Status:** Planned 2026-12-14; not run yet. Results are pending.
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

The first two let DNS through to the VCN resolver. The third refuses the rest of the link-local range, the endpoint's port 80 included. A systemd unit, `namuroh-metadata-block.service`, inserts them again after Docker starts. Nothing is saved to `/etc/iptables/rules.v4`, which stays as `base.sh` left it.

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
- **No secret is read.** Containers read the instance's OCID and nothing else, and the results say only whether it matched the host's read.
- **Nothing outside the VM changes:** no Terraform, no console, no security list.
- **IMDSv2 only** (`infra/compute.tf`): every read sends Oracle's header, `Authorization: Bearer Oracle`, to a path under `/opc/v2/`. Without it the endpoint answers 401 (ADR 0011).
- **Probe images,** pinned by digest at the run: busybox, as in the deployer's own metadata check (`deploy/deployer/deployer.sh`), and an image with curl for the HTTP reads.

Not in this spike: reading Vault itself (the secrets spike did, #78); Docker's data on the `/data` volume (the setup script, #126); IPv6, which the VCN doesn't have (`infra/network.tf`).

## Steps

0. **Baseline.**
   - Save `iptables-save` to a file for step 7, and a checksum of `/etc/iptables/rules.v4`.
   - Record `iptables -V` (its backend, `nf_tables` or `legacy`), `uname -r` and the Ubuntu codename.
   - The host reads the endpoint: `curl -s -o /dev/null -w '%{http_code}' -H 'Authorization: Bearer Oracle' http://169.254.169.254/opc/v2/instance/id`. Expect 200.
1. **Docker, rootful,** from Docker's apt repository for that codename. Record `docker version`, the Firewall Backend in `docker info` (expect `iptables`), and `iptables -S DOCKER-USER` as Docker leaves it.
2. **Before the rule.** Make a user-defined network, `spike-meta`. From a container on the default bridge, and from one on `spike-meta`:
   - the deployer's check, a bare TCP connect: `nc -z -w 3 169.254.169.254 80` in busybox. Expect it to connect;
   - a read of `/opc/v2/instance/id` with Oracle's header. Expect 200, and the same OCID the host read;
   - the nameserver in the container's `/etc/resolv.conf`.
3. **The rule.** The three commands above, by hand. `iptables -S DOCKER-USER` shows them first, in that order.
4. **After the rule.**
   - From a container on each network: the TCP connect and the read both fail. Record how: refused, or timed out.
   - From a container on each network: a public name resolves, and an HTTPS request to a public site succeeds.
   - From a container on the host's network (`docker run --rm --network host`): the read returns 200.
   - From the host itself: the read returns 200.
5. **A Docker restart.**
   - With the rules inserted by hand and no unit: `systemctl restart docker`, then `iptables -S DOCKER-USER`. Record whether the rules survived on their own.
   - Then install and enable the unit, and restart Docker again: the three rules, once each, still first. Step 4's checks from both networks pass again.
6. **A reboot with the unit.**
   - Before rebooting, start a probe container on each network with `--restart always`. Each tries the endpoint once a second from the moment it starts, and logs each try with a timestamp.
   - `systemctl reboot`. After boot: the unit is active, and the journal shows it ran after `docker.service` started. The three rules, once each, first. All of step 4's checks again.
   - The probes' logs: any try that connected before the unit finished is the window after boot. Record its length.
7. **Tidy up.** Remove the probe containers, `spike-meta` and the probe images. Disable and delete the unit, then `systemctl daemon-reload`. Delete the three rules. Run `iptables-save` again, and diff it against step 0's, ignoring counters: expect only Docker's own chains and rules. `rules.v4`'s checksum matches step 0's. Docker stays installed, for the setup script (#126).

## Results

Not run yet. Planned 2026-12-14, on production's VM.

| Check | Result |
|---|---|
| 0. Ubuntu codename, kernel, and iptables' version and backend | **Pending.** |
| 0. The host reads the endpoint (expect 200) | **Pending.** |
| 1. Docker's version, and its Firewall Backend (expect `iptables`) | **Pending.** |
| 1. `DOCKER-USER` as Docker leaves it | **Pending.** |
| 2. Default bridge, before the rule: connects, and reads the instance's OCID | **Pending.** |
| 2. `spike-meta`, before the rule: connects, and reads the instance's OCID | **Pending.** |
| 2. The nameserver in each container's `resolv.conf` | **Pending.** |
| 3. The three rules first in `DOCKER-USER`, in order | **Pending.** |
| 4. Default bridge, after the rule: the connect and the read both fail, and how | **Pending.** |
| 4. `spike-meta`, after the rule: the connect and the read both fail, and how | **Pending.** |
| 4. DNS from both networks | **Pending.** |
| 4. The internet from both networks | **Pending.** |
| 4. A container on the host's network reads the endpoint (expect 200) | **Pending.** |
| 4. The host reads the endpoint (expect 200) | **Pending.** |
| 5. A Docker restart with no unit: did the rules survive on their own? | **Pending.** |
| 5. A Docker restart with the unit: each rule once, first; step 4's checks | **Pending.** |
| 6. After a reboot: the unit ran after Docker; each rule once, first | **Pending.** |
| 6. After a reboot: step 4's checks | **Pending.** |
| 6. The window after boot: any probe try that connected before the unit finished | **Pending.** |
| 7. Tidy up: unit and rules gone; `iptables-save` against step 0's; `rules.v4` unchanged | **Pending.** |

Probe images, by digest: **Pending.**

### The unit

`namuroh-metadata-block.service`, as run: **Pending.**

### Findings

**Pending.** To fill in after the run:

1. **Does the rule cut containers off under rootful Docker?** **Pending.**
2. **DNS through the VCN resolver.** **Pending.**
3. **The host and the host's network.** **Pending.**
4. **Docker restarts and reboots.** **Pending.**
5. **The window after boot.** **Pending.**
6. **What the setup script (#126) takes from this.** **Pending.**

### Cleanup

**Pending** (step 7). To record when done:
- the probe containers, `spike-meta` and the probe images removed;
- the unit disabled and deleted, and the three rules deleted;
- `iptables-save` against step 0's, ignoring counters: only Docker's own chains and rules differ;
- `/etc/iptables/rules.v4`'s checksum as in step 0;
- Docker left installed, for the setup script (#126).
