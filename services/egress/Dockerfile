# A service's way to its one outside source (ADR 0021, "Egress"): Caddy's
# stock image, the app server's base (services/app), pinned by digest. The
# compose files run it once for each source. Listens on 8080.
FROM caddy:2.11.9-alpine@sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0
COPY Caddyfile /etc/caddy/Caddyfile
USER nobody
EXPOSE 8080
