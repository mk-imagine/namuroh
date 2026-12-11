#!/bin/sh
# Apply the admin folder as the admin user, then each service folder as its owner.
set -eu
DB_USER="$ADMIN_USER" DB_PASSWORD="$ADMIN_PASSWORD" python migrate.py /migrations/_admin
DB_USER=svc_go   DB_PASSWORD="$MIG_SVC_GO_PASSWORD"   python migrate.py /migrations/svc_go
DB_USER=svc_rust DB_PASSWORD="$MIG_SVC_RUST_PASSWORD" python migrate.py /migrations/svc_rust
