# The reverse proxy (ADR 0017, #35, #36): Caddy, built with its rate-limit
# plugin. Stock images, pinned by digest; the plugin pinned by commit.
FROM caddy:2.11.9-builder-alpine@sha256:9b3b78b3c3217d80a9c3b1ed0bef225f88a08b13b6ab49d2acb9c25236ce2d8b AS build
# No file capability on the binary (#251): the builder sets
# cap_net_bind_service on it by default (XCADDY_SETCAP=1), and a binary
# carrying one won't start in a container that has dropped it, as the
# compose files drop every capability. Caddy needs none: it runs as root
# here, and Docker lets a container bind ports below 1024 without one
# (net.ipv4.ip_unprivileged_port_start=0).
ENV XCADDY_SETCAP=0
RUN xcaddy build v2.11.9 --with github.com/mholt/caddy-ratelimit@5625512f24f6

FROM caddy:2.11.9-alpine@sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0
COPY --from=build /usr/bin/caddy /usr/bin/caddy
COPY Caddyfile /etc/caddy/Caddyfile
