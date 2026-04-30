-- Initial schema and seed data for the payment service.

CREATE EXTENSION IF NOT EXISTS pg_stat_statements;

CREATE TABLE IF NOT EXISTS users (
    id          SERIAL PRIMARY KEY,
    email       VARCHAR(255) NOT NULL UNIQUE,
    name        VARCHAR(255) NOT NULL,
    created_at  TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS payments (
    id          UUID PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES users(id),
    amount      NUMERIC(12, 2) NOT NULL,
    currency    VARCHAR(3) NOT NULL DEFAULT 'KRW',
    status      VARCHAR(20) NOT NULL DEFAULT 'pending',
    card_last4  VARCHAR(4) NOT NULL,
    created_at  TIMESTAMPTZ DEFAULT NOW(),
    updated_at  TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_payments_user_id    ON payments(user_id);
CREATE INDEX IF NOT EXISTS idx_payments_status     ON payments(status);
CREATE INDEX IF NOT EXISTS idx_payments_created_at ON payments(created_at);

INSERT INTO users (email, name) VALUES
    ('alice@example.com',   'Alice Kim'),
    ('bob@example.com',     'Bob Lee'),
    ('carol@example.com',   'Carol Park'),
    ('dave@example.com',    'Dave Choi'),
    ('eve@example.com',     'Eve Jung')
ON CONFLICT (email) DO NOTHING;
