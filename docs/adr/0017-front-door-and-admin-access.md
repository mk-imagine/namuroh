# ADR 0017: Production's front door and admin access

**Status:** Accepted (2026-12-14). Proposed the same day.
**Spike:** none yet. The reverse proxy is built and tested with #35 and #36; the network is in `infra/` (#89).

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
- Its config is a file in the repository, not labels read from Docker, so the internet-facing container never holds the Docker socket, which amounts to root on the VM (ADR 0013's reasoning).
- **Why not the others:**
  - **Traefik** builds its routes from Docker labels, which pays off when public hostnames come and go. Here only two hostnames face the internet, and new services go behind the gateway, not the proxy. Its Docker provider needs the socket.
  - **HAProxy** has the strongest built-in rate limiting, but getting and renewing certificates needs a separate ACME client and a reload hook.
  - **nginx** has built-in rate limiting too, with the same separate ACME client.

**Rate limiting lives at the proxy** (decided 2026-12-14), per client address, which only the proxy sees: tight limits on `/login` and `/callback`, looser ones on everything else. The gateway stays as it is.

**Admins come in over WireGuard** (decided 2026-12-14), as on namurim: one UDP port, then SSH to the VM's tunnel address.
- **No public SSH.** Port 22 opens only while setting up WireGuard, or for break-glass access, and only from one address (`allow_public_ssh`, `ssh_source_cidr`). Then it closes again.
- **Admin-only tools are reached over WireGuard,** never through the proxy or a public port.
- **Alternatives:** OCI Bastion opens no port at all, but every session goes through the console or CLI; SSH from one address breaks when that address changes, and leaves SSH open to it.

## Consequences

- **Two things on the VM face the internet:** Caddy, on ports 80 and 443, and WireGuard, on its UDP port.
- **WireGuard's keys** are another secret per admin device, kept as on namurim.
- **Caddy's certificates** live on the data volume, so a rebuilt VM keeps them, and Let's Encrypt's rate limits don't bite.
- **Caddy's rate-limit plugin** means our own image (built with xcaddy). Dependabot follows Caddy's image, and the plugin moves with it.
- **A dashboard for admins through the website** is shelved. It would be another service behind the gateway and its sign-in, decided when it comes.

## Open

- **#35 and #36, built and tested:** HTTPS only, HSTS, the redirects, the gateway's cookie `Secure`, and the limits' values.
- **The VM's own setup:** WireGuard, Docker on the data volume, and the firewall rule that keeps containers off the metadata endpoint (ADR 0013). Scripted, as namurim's host scripts are.
