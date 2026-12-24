# Redis for the gateway's sessions (ADR 0006, #30): the stock image and a
# start script, nothing else.
FROM redis:8.12.2-alpine@sha256:7c001f908c1ff6b7cb87fabf75dce17abea4de0f4a4a1e26d94a43a7c2a4ddb2
COPY --chmod=755 start.sh /usr/local/bin/namuroh-redis
# As redis from the start (#251). Started as root, the stock entrypoint
# fixes /data's owner and then drops to redis, which takes capabilities the
# compose files drop; without them it would run Redis as a root that can't
# open the volume's files, which are redis's. The image's /data is redis's,
# so a new volume is too.
USER redis
ENTRYPOINT ["namuroh-redis"]
