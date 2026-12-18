-- ============================================================
-- Orbix — demo database
-- ============================================================
-- Seeded into the Postgres container the compose file already starts, so a
-- fresh clone has something to publish an API from without reaching the
-- network. It used to point at a host the maintainer owned, which made every
-- new install depend on a machine its operator did not control, and put that
-- host's credentials in a connection row on someone else's disk.
--
-- Runs once, on first boot, when the data volume is empty. `docker compose
-- down -v` and it is rebuilt from scratch.
--
-- The role below is SELECT-only. Orbix refuses writes at the transport layer
-- regardless, but a demo is the wrong place to rely on one line of defence.
-- Its password is not a secret: it grants read access to invented data and is
-- reachable only from inside the compose network.
-- ============================================================

CREATE DATABASE orbix_demo;

\connect orbix_demo

CREATE TABLE customers (
    id          SERIAL PRIMARY KEY,
    name        TEXT        NOT NULL,
    email       TEXT        NOT NULL UNIQUE,
    country     CHAR(2)     NOT NULL,
    signed_up   DATE        NOT NULL
);

CREATE TABLE orders (
    id           SERIAL PRIMARY KEY,
    customer_id  INTEGER     NOT NULL REFERENCES customers(id),
    product      TEXT        NOT NULL,
    amount_cents INTEGER     NOT NULL CHECK (amount_cents >= 0),
    status       TEXT        NOT NULL CHECK (status IN ('paid', 'pending', 'refunded')),
    ordered_at   TIMESTAMPTZ NOT NULL
);

CREATE INDEX idx_orders_customer ON orders(customer_id);
CREATE INDEX idx_orders_status   ON orders(status);

INSERT INTO customers (name, email, country, signed_up) VALUES
    ('Ada Lovelace',      'ada@example.com',      'GB', '2026-01-14'),
    ('Grace Hopper',      'grace@example.com',    'US', '2026-01-22'),
    ('Alan Turing',       'alan@example.com',     'GB', '2026-02-03'),
    ('Katherine Johnson', 'katherine@example.com','US', '2026-02-11'),
    ('Edsger Dijkstra',   'edsger@example.com',   'NL', '2026-03-02'),
    ('Barbara Liskov',    'barbara@example.com',  'US', '2026-03-19'),
    ('Tony Hoare',        'tony@example.com',     'GB', '2026-04-07'),
    ('Margaret Hamilton', 'margaret@example.com', 'US', '2026-04-25'),
    ('Donald Knuth',      'donald@example.com',   'US', '2026-05-09'),
    ('Radia Perlman',     'radia@example.com',    'US', '2026-05-30'),
    ('Leslie Lamport',    'leslie@example.com',   'US', '2026-06-12'),
    ('Shafi Goldwasser',  'shafi@example.com',    'IL', '2026-06-28');

INSERT INTO orders (customer_id, product, amount_cents, status, ordered_at) VALUES
    ( 1, 'Annual licence',      24900, 'paid',     '2026-01-15 09:12:00+00'),
    ( 1, 'Support add-on',       4900, 'paid',     '2026-02-15 09:12:00+00'),
    ( 2, 'Annual licence',      24900, 'paid',     '2026-01-23 14:40:00+00'),
    ( 2, 'Extra seat',           9900, 'pending',  '2026-07-02 11:05:00+00'),
    ( 3, 'Monthly licence',      2900, 'paid',     '2026-02-04 08:00:00+00'),
    ( 3, 'Monthly licence',      2900, 'paid',     '2026-03-04 08:00:00+00'),
    ( 3, 'Monthly licence',      2900, 'refunded', '2026-04-04 08:00:00+00'),
    ( 4, 'Annual licence',      24900, 'paid',     '2026-02-12 16:22:00+00'),
    ( 5, 'Monthly licence',      2900, 'paid',     '2026-03-03 07:45:00+00'),
    ( 5, 'Training day',        79900, 'paid',     '2026-05-20 09:00:00+00'),
    ( 6, 'Annual licence',      24900, 'paid',     '2026-03-20 13:30:00+00'),
    ( 6, 'Extra seat',           9900, 'paid',     '2026-04-01 10:15:00+00'),
    ( 6, 'Extra seat',           9900, 'pending',  '2026-07-11 10:15:00+00'),
    ( 7, 'Monthly licence',      2900, 'paid',     '2026-04-08 06:30:00+00'),
    ( 8, 'Annual licence',      24900, 'paid',     '2026-04-26 17:50:00+00'),
    ( 8, 'Support add-on',       4900, 'refunded', '2026-06-01 12:00:00+00'),
    ( 9, 'Training day',        79900, 'paid',     '2026-05-10 09:00:00+00'),
    (10, 'Monthly licence',      2900, 'paid',     '2026-05-31 20:10:00+00'),
    (10, 'Monthly licence',      2900, 'paid',     '2026-06-30 20:10:00+00'),
    (10, 'Annual licence',      24900, 'pending',  '2026-07-15 20:10:00+00'),
    (11, 'Annual licence',      24900, 'paid',     '2026-06-13 11:11:00+00'),
    (12, 'Monthly licence',      2900, 'paid',     '2026-06-29 15:45:00+00'),
    (12, 'Support add-on',       4900, 'paid',     '2026-07-29 15:45:00+00');

-- ── Read-only role ──────────────────────────────────────────────────
CREATE ROLE orbix_demo_ro WITH LOGIN PASSWORD 'orbix_demo_readonly';

GRANT CONNECT ON DATABASE orbix_demo TO orbix_demo_ro;
GRANT USAGE   ON SCHEMA public       TO orbix_demo_ro;
GRANT SELECT  ON ALL TABLES IN SCHEMA public TO orbix_demo_ro;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO orbix_demo_ro;

-- No INSERT, UPDATE, DELETE or CREATE anywhere. Connecting as this role, the
-- connection test reports a read-only set of privileges, which is what the
-- demo should be teaching.
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
