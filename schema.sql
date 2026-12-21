CREATE TABLE IF NOT EXISTS booking_users (
    id TEXT PRIMARY KEY DEFAULT ('account:' || gen_random_uuid()::text),
    name TEXT NOT NULL UNIQUE,
    role TEXT NOT NULL CHECK (role IN ('member', 'viewer')),
    token_hash BYTEA NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS bookings (
	id          BIGSERIAL PRIMARY KEY,
	resource_id TEXT        NOT NULL,
	user_id     TEXT        NOT NULL,
	slot_start  TIMESTAMPTZ NOT NULL,
	status      TEXT        NOT NULL DEFAULT 'active',
	created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
-- один активный слот на ресурс; защита от гонки на уровне БД
CREATE UNIQUE INDEX IF NOT EXISTS bookings_active_slot
	ON bookings (resource_id, slot_start) WHERE status = 'active';
