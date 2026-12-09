-- Stage 40: after-alert status ("are you safe?"), SMS fallback through the gateway phone, drills.
-- Additive. Phone numbers are stored only sealed (delivery/seal.py), as everywhere since Stage 18.

-- An SMS subscriber that is the fallback of one app device: texted only when that device has not
-- confirmed an orange or red alert in time (delivery/fallback.py). NULL: an ordinary subscriber.
ALTER TABLE subscribers ADD COLUMN IF NOT EXISTS fallback_for varchar(32);

-- Phones that turned on check-ins in the app (opt-in). The secret is kept only as a SHA-256.
CREATE TABLE IF NOT EXISTS app_devices (
    device_id   varchar(32) PRIMARY KEY,
    secret_hash char(64) NOT NULL,
    wards       varchar(300) NOT NULL,             -- comma-separated ward ids
    language    varchar(4) NOT NULL,
    test        boolean NOT NULL DEFAULT true,     -- takes TEST alerts
    consent_at  timestamptz NOT NULL,
    created_at  timestamptz NOT NULL,
    active      boolean NOT NULL DEFAULT true
);

-- "This phone got alert X, message #n": sent by the app after its own signature check.
CREATE TABLE IF NOT EXISTS delivery_receipts (
    alert_id    varchar(40) NOT NULL,
    sequence    integer NOT NULL,
    device_id   varchar(32) NOT NULL REFERENCES app_devices (device_id) ON DELETE CASCADE,
    received_at timestamptz NOT NULL,
    via         varchar(8) NOT NULL CHECK (via IN ('push', 'pull')),
    PRIMARY KEY (alert_id, sequence, device_id)
);

-- Safe / need help, from the app or by SMS. alert_id NULL: an SMS from an unknown number or with
-- no alert in force to link it to; it is still shown to operators.
CREATE TABLE IF NOT EXISTS alert_status (
    id            serial PRIMARY KEY,
    alert_id      varchar(40),
    ward_id       varchar(16),
    status        varchar(8) NOT NULL CHECK (status IN ('safe', 'help')),
    source        varchar(8) NOT NULL CHECK (source IN ('app', 'sms')),
    device_id     varchar(32),
    subscriber_id varchar(32),
    sealed        text,                            -- the number, sealed, if there is one
    hint          varchar(64),                     -- masked number or 'app'
    cell          varchar(16),                     -- H3 res 8, only with 'help' from the app
    is_test       boolean NOT NULL,
    received_at   timestamptz NOT NULL
);
CREATE INDEX IF NOT EXISTS alert_status_alert ON alert_status (alert_id);

-- Texts for the gateway phone to send: alert fallbacks and replies. Sealed numbers only; the
-- SMS bridge (delivery/sms_bridge.py) opens them when the phone takes a message.
CREATE TABLE IF NOT EXISTS sms_outbox (
    id            serial PRIMARY KEY,
    purpose       varchar(12) NOT NULL CHECK (purpose IN ('alert', 'fallback', 'reply')),
    alert_id      varchar(40),
    sequence      integer,
    subscriber_id varchar(32),
    sealed        text NOT NULL,
    hint          varchar(64) NOT NULL,
    body          text NOT NULL,
    is_test       boolean NOT NULL,
    status        varchar(10) NOT NULL DEFAULT 'queued'
                  CHECK (status IN ('queued', 'claimed', 'sent', 'failed')),
    created_at    timestamptz NOT NULL,
    claimed_at    timestamptz,
    sent_at       timestamptz,
    detail        varchar(200)
);
CREATE INDEX IF NOT EXISTS sms_outbox_status ON sms_outbox (status, created_at);

-- Texts the gateway phone received. The same text from the same number at the same time is
-- stored once, so a resend by the phone is harmless.
CREATE TABLE IF NOT EXISTS sms_inbox (
    id          serial PRIMARY KEY,
    lookup      char(64) NOT NULL,                 -- keyed hash of the number (delivery/seal.py)
    sealed      text NOT NULL,
    hint        varchar(64) NOT NULL,
    body        varchar(400) NOT NULL,
    received_at timestamptz NOT NULL,
    stored_at   timestamptz NOT NULL,
    verdict     varchar(8) NOT NULL CHECK (verdict IN ('safe', 'help', 'unknown')),
    alert_id    varchar(40),
    status_id   integer REFERENCES alert_status (id) ON DELETE SET NULL,
    UNIQUE (lookup, received_at, body)
);
