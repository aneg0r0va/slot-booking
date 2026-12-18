#!/usr/bin/env bash
set -euo pipefail

psql --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" --set=ON_ERROR_STOP=1 \
  --set=monitor_password="$POSTGRES_EXPORTER_PASSWORD" <<'SQL'
CREATE ROLE booking_monitor LOGIN PASSWORD :'monitor_password';
GRANT pg_monitor TO booking_monitor;
SQL
