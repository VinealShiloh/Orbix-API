-- ============================================================
-- Orbix — demo database
-- ============================================================
-- Four tables of invented commerce data, attached to the first account so a
-- fresh clone has something to publish an API from immediately.
--
-- Seeded into the Postgres this project already starts. It used to live on a
-- host the maintainer owned, which made every install depend on a machine its
-- operator did not control and put that host's credentials in a connection
-- row on someone else's disk. Nothing here leaves your machine.
--
-- Runs once, on first boot, when the data volume is empty. One file serves
-- both deploys: mounted into docker-entrypoint-initdb.d by docker-compose.yml,
-- and run by docker/selfhost/entrypoint.sh after schema.sql.
--
-- The tables and rows below are unchanged from the original seed.
-- ============================================================

CREATE DATABASE orbix_demo;

\connect orbix_demo

-- ============================================================
-- CUSTOMERS
-- ============================================================
CREATE TABLE customers (
    id         SERIAL PRIMARY KEY,
    first_name VARCHAR(100) NOT NULL,
    last_name  VARCHAR(100) NOT NULL,
    email      VARCHAR(255) UNIQUE NOT NULL,
    country    VARCHAR(100),
    city       VARCHAR(100),
    plan       VARCHAR(20) DEFAULT 'free',
    is_active  BOOLEAN DEFAULT TRUE,
    created_at TIMESTAMP DEFAULT NOW()
);

INSERT INTO customers (first_name, last_name, email, country, city, plan, is_active, created_at) VALUES
('James',    'Carter',    'james.carter@example.com',    'United States', 'New York',       'pro',     true,  NOW() - INTERVAL '120 days'),
('Sofia',    'Mendes',    'sofia.mendes@example.com',    'Brazil',        'São Paulo',      'starter', true,  NOW() - INTERVAL '110 days'),
('Liam',     'Johnson',   'liam.johnson@example.com',    'United Kingdom','London',         'free',    true,  NOW() - INTERVAL '105 days'),
('Aiko',     'Tanaka',    'aiko.tanaka@example.com',     'Japan',         'Tokyo',          'pro',     true,  NOW() - INTERVAL '98 days'),
('Noah',     'Williams',  'noah.williams@example.com',   'Canada',        'Toronto',        'starter', true,  NOW() - INTERVAL '95 days'),
('Emma',     'Davis',     'emma.davis@example.com',      'Australia',     'Sydney',         'free',    true,  NOW() - INTERVAL '90 days'),
('Lucas',    'Garcia',    'lucas.garcia@example.com',    'Spain',         'Madrid',         'pro',     true,  NOW() - INTERVAL '85 days'),
('Mia',      'Martinez',  'mia.martinez@example.com',    'Mexico',        'Mexico City',    'starter', true,  NOW() - INTERVAL '80 days'),
('Ethan',    'Brown',     'ethan.brown@example.com',     'United States', 'Chicago',        'free',    false, NOW() - INTERVAL '75 days'),
('Olivia',   'Wilson',    'olivia.wilson@example.com',   'Germany',       'Berlin',         'pro',     true,  NOW() - INTERVAL '70 days'),
('Alexander','Lee',       'alex.lee@example.com',        'South Korea',   'Seoul',          'starter', true,  NOW() - INTERVAL '68 days'),
('Isabella', 'Taylor',    'isabella.taylor@example.com', 'United States', 'Los Angeles',    'free',    true,  NOW() - INTERVAL '65 days'),
('Mason',    'Anderson',  'mason.anderson@example.com',  'Canada',        'Vancouver',      'pro',     true,  NOW() - INTERVAL '60 days'),
('Ava',      'Thomas',    'ava.thomas@example.com',      'France',        'Paris',          'starter', true,  NOW() - INTERVAL '58 days'),
('William',  'Jackson',   'william.jackson@example.com', 'United States', 'Houston',        'free',    true,  NOW() - INTERVAL '55 days'),
('Charlotte','White',     'charlotte.white@example.com', 'Netherlands',   'Amsterdam',      'pro',     true,  NOW() - INTERVAL '50 days'),
('Benjamin', 'Harris',    'ben.harris@example.com',      'United States', 'San Francisco',  'starter', false, NOW() - INTERVAL '45 days'),
('Amelia',   'Martin',    'amelia.martin@example.com',   'India',         'Mumbai',         'free',    true,  NOW() - INTERVAL '42 days'),
('Henry',    'Thompson',  'henry.thompson@example.com',  'United Kingdom','Manchester',     'pro',     true,  NOW() - INTERVAL '38 days'),
('Harper',   'Moore',     'harper.moore@example.com',    'United States', 'Seattle',        'starter', true,  NOW() - INTERVAL '35 days'),
('Sebastian','Clark',     'seb.clark@example.com',       'Australia',     'Melbourne',      'free',    true,  NOW() - INTERVAL '30 days'),
('Evelyn',   'Rodriguez', 'evelyn.rod@example.com',      'United States', 'Miami',          'pro',     true,  NOW() - INTERVAL '28 days'),
('Jack',     'Lewis',     'jack.lewis@example.com',      'Ireland',       'Dublin',         'starter', true,  NOW() - INTERVAL '25 days'),
('Aria',     'Walker',    'aria.walker@example.com',     'United States', 'Austin',         'free',    true,  NOW() - INTERVAL '20 days'),
('Daniel',   'Hall',      'daniel.hall@example.com',     'Singapore',     'Singapore',      'pro',     true,  NOW() - INTERVAL '15 days'),
('Scarlett', 'Allen',     'scarlett.allen@example.com',  'United States', 'Denver',         'starter', true,  NOW() - INTERVAL '12 days'),
('Owen',     'Young',     'owen.young@example.com',      'New Zealand',   'Auckland',       'free',    true,  NOW() - INTERVAL '10 days'),
('Victoria', 'King',      'victoria.king@example.com',   'United States', 'Boston',         'pro',     true,  NOW() - INTERVAL '8 days'),
('Elijah',   'Wright',    'elijah.wright@example.com',   'Canada',        'Montreal',       'starter', true,  NOW() - INTERVAL '5 days'),
('Grace',    'Scott',     'grace.scott@example.com',     'United States', 'Phoenix',        'free',    true,  NOW() - INTERVAL '2 days');

-- ============================================================
-- PRODUCTS
-- ============================================================
CREATE TABLE products (
    id          SERIAL PRIMARY KEY,
    name        VARCHAR(255) NOT NULL,
    category    VARCHAR(100),
    price       DECIMAL(10,2) NOT NULL,
    stock       INTEGER DEFAULT 0,
    sku         VARCHAR(50) UNIQUE,
    is_active   BOOLEAN DEFAULT TRUE,
    created_at  TIMESTAMP DEFAULT NOW()
);

INSERT INTO products (name, category, price, stock, sku, is_active) VALUES
('Wireless Noise-Cancelling Headphones', 'Electronics',   149.99,  320, 'ELEC-001', true),
('Mechanical Keyboard RGB',              'Electronics',    89.99,   210, 'ELEC-002', true),
('USB-C Hub 7-in-1',                     'Electronics',    39.99,   540, 'ELEC-003', true),
('27" 4K Monitor',                       'Electronics',   499.99,   85, 'ELEC-004', true),
('Portable SSD 1TB',                     'Electronics',    79.99,   430, 'ELEC-005', true),
('Webcam 4K HD',                         'Electronics',    69.99,   175, 'ELEC-006', true),
('Standing Desk Converter',              'Furniture',     129.99,   95, 'FURN-001', true),
('Ergonomic Office Chair',               'Furniture',     349.99,   60, 'FURN-002', true),
('Monitor Arm Dual',                     'Furniture',      59.99,  140, 'FURN-003', true),
('Under-desk Cable Tray',                'Furniture',      19.99,  380, 'FURN-004', true),
('Laptop Stand Aluminium',               'Accessories',    34.99,  290, 'ACC-001',  true),
('Mouse Pad XL',                         'Accessories',    14.99,  610, 'ACC-002',  true),
('Blue Light Glasses',                   'Accessories',    24.99,  240, 'ACC-003',  true),
('Cable Management Kit',                 'Accessories',    12.99,  480, 'ACC-004',  true),
('Desk Organizer Set',                   'Accessories',    29.99,  195, 'ACC-005',  true),
('Plant Pot Ceramic Small',              'Decor',          9.99,   520, 'DEC-001',  true),
('LED Desk Lamp',                        'Decor',          44.99,  165, 'DEC-002',  true),
('Whiteboard 60x90',                     'Decor',          54.99,   70, 'DEC-003',  true),
('Noise Machine',                        'Electronics',    49.99,  130, 'ELEC-007', true),
('Smart Power Strip',                    'Electronics',    34.99,  280, 'ELEC-008', false);

-- ============================================================
-- ORDERS
-- ============================================================
CREATE TABLE orders (
    id          SERIAL PRIMARY KEY,
    customer_id INTEGER NOT NULL REFERENCES customers(id),
    status      VARCHAR(50) DEFAULT 'pending',
    total       DECIMAL(10,2) NOT NULL,
    currency    VARCHAR(10) DEFAULT 'USD',
    notes       TEXT,
    created_at  TIMESTAMP DEFAULT NOW(),
    updated_at  TIMESTAMP DEFAULT NOW()
);

INSERT INTO orders (customer_id, status, total, currency, created_at) VALUES
(1,  'delivered',  239.98, 'USD', NOW() - INTERVAL '115 days'),
(2,  'delivered',  149.99, 'USD', NOW() - INTERVAL '108 days'),
(3,  'delivered',   89.99, 'GBP', NOW() - INTERVAL '102 days'),
(4,  'delivered',  579.98, 'JPY', NOW() - INTERVAL '96 days'),
(5,  'delivered',   39.99, 'CAD', NOW() - INTERVAL '93 days'),
(6,  'delivered',  499.99, 'AUD', NOW() - INTERVAL '88 days'),
(7,  'delivered',  179.98, 'EUR', NOW() - INTERVAL '83 days'),
(8,  'shipped',    129.99, 'MXN', NOW() - INTERVAL '78 days'),
(1,  'delivered',   79.99, 'USD', NOW() - INTERVAL '72 days'),
(10, 'delivered',  409.98, 'EUR', NOW() - INTERVAL '68 days'),
(11, 'delivered',   54.98, 'KRW', NOW() - INTERVAL '65 days'),
(12, 'shipped',     44.99, 'USD', NOW() - INTERVAL '62 days'),
(13, 'delivered',  389.98, 'CAD', NOW() - INTERVAL '58 days'),
(14, 'delivered',   69.99, 'EUR', NOW() - INTERVAL '56 days'),
(15, 'processing',  29.98, 'USD', NOW() - INTERVAL '52 days'),
(16, 'delivered',  534.98, 'EUR', NOW() - INTERVAL '48 days'),
(4,  'delivered',   34.99, 'JPY', NOW() - INTERVAL '44 days'),
(18, 'shipped',     79.99, 'INR', NOW() - INTERVAL '40 days'),
(19, 'delivered',  174.98, 'GBP', NOW() - INTERVAL '36 days'),
(20, 'delivered',  349.99, 'USD', NOW() - INTERVAL '33 days'),
(21, 'processing',  59.99, 'AUD', NOW() - INTERVAL '28 days'),
(22, 'delivered',  194.98, 'USD', NOW() - INTERVAL '26 days'),
(23, 'shipped',     24.99, 'EUR', NOW() - INTERVAL '22 days'),
(24, 'pending',     12.99, 'USD', NOW() - INTERVAL '18 days'),
(25, 'delivered',  534.98, 'SGD', NOW() - INTERVAL '14 days'),
(26, 'processing',  89.99, 'USD', NOW() - INTERVAL '11 days'),
(1,  'shipped',    149.99, 'USD', NOW() - INTERVAL '7 days'),
(28, 'pending',    499.99, 'USD', NOW() - INTERVAL '4 days'),
(29, 'pending',     39.99, 'CAD', NOW() - INTERVAL '2 days'),
(30, 'pending',     14.99, 'USD', NOW() - INTERVAL '1 day');

-- ============================================================
-- ORDER ITEMS
-- ============================================================
CREATE TABLE order_items (
    id          SERIAL PRIMARY KEY,
    order_id    INTEGER NOT NULL REFERENCES orders(id),
    product_id  INTEGER NOT NULL REFERENCES products(id),
    quantity    INTEGER NOT NULL DEFAULT 1,
    unit_price  DECIMAL(10,2) NOT NULL,
    created_at  TIMESTAMP DEFAULT NOW()
);

INSERT INTO order_items (order_id, product_id, quantity, unit_price) VALUES
(1,  1,  1, 149.99),
(1,  2,  1,  89.99),
(2,  1,  1, 149.99),
(3,  2,  1,  89.99),
(4,  4,  1, 499.99),
(4,  3,  2,  39.99),
(5,  3,  1,  39.99),
(6,  4,  1, 499.99),
(7,  7,  1, 129.99),
(7,  16, 1,   9.99),
(7,  12, 1,  14.99),
(7,  14, 1,  24.99),
(8,  7,  1, 129.99),
(9,  5,  1,  79.99),
(10, 8,  1, 349.99),
(10, 9,  1,  59.99),
(11, 16, 2,   9.99),
(11, 14, 1,  12.99),
(11, 15, 1,  29.99),
(12, 17, 1,  44.99),
(13, 8,  1, 349.99),
(13, 11, 1,  34.99),
(14, 6,  1,  69.99),
(15, 16, 2,   9.99),
(15, 14, 1,  12.99),
(16, 4,  1, 499.99),
(16, 9,  1,  59.99),
(17, 19, 1,  34.99),
(18, 5,  1,  79.99),
(19, 1,  1, 149.99),
(19, 13, 1,  24.99),
(20, 8,  1, 349.99),
(21, 9,  1,  59.99),
(22, 1,  1, 149.99),
(22, 11, 1,  34.99),
(22, 14, 1,  12.99),
(23, 13, 1,  24.99),
(24, 14, 1,  12.99),
(25, 4,  1, 499.99),
(25, 9,  1,  59.99),
(26, 2,  1,  89.99),
(27, 1,  1, 149.99),
(28, 4,  1, 499.99),
(29, 3,  1,  39.99),
(30, 12, 1,  14.99);

-- ============================================================
-- Verify
-- ============================================================
SELECT 'customers' AS table_name, COUNT(*) AS rows FROM customers
UNION ALL
SELECT 'products',  COUNT(*) FROM products
UNION ALL
SELECT 'orders',    COUNT(*) FROM orders
UNION ALL
SELECT 'order_items', COUNT(*) FROM order_items;

-- ============================================================
-- Read-only role
-- ============================================================
-- Orbix refuses writes at the transport layer regardless, but a demo is the
-- wrong place to lean on a single defence — and a connection whose role is
-- genuinely read-only is what the demo should be teaching.
--
-- This password is not a secret. It grants SELECT on invented data and is
-- reachable only from inside the compose network, so it is committed on
-- purpose. Never point DEMO_DB_* at a real database: the values are baked
-- into the auto-created connection row.
CREATE ROLE orbix_demo_ro WITH LOGIN PASSWORD 'orbix_demo_readonly';

GRANT CONNECT ON DATABASE orbix_demo TO orbix_demo_ro;
GRANT USAGE   ON SCHEMA public       TO orbix_demo_ro;
GRANT SELECT  ON ALL TABLES IN SCHEMA public TO orbix_demo_ro;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO orbix_demo_ro;

REVOKE CREATE ON SCHEMA public FROM PUBLIC;
