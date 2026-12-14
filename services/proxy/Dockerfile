# The reverse proxy (ADR 0017, #35, #36): Caddy, built with its rate-limit
# plugin. Stock images, pinned by digest; the plugin pinned by commit.
FROM caddy:2.11.9-builder-alpine@sha256:9b3b78b3c3217d80a9c3b1ed0bef225f88a08b13b6ab49d2acb9c25236ce2d8b AS build
RUN xcaddy build v2.11.9 --with github.com/mholt/caddy-ratelimit@5625512f24f6

FROM caddy:2.11.9-alpine@sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0
COPY --from=build /usr/bin/caddy /usr/bin/caddy
COPY Caddyfile /etc/caddy/Caddyfile
