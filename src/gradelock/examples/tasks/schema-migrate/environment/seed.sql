CREATE TABLE plans (
    code TEXT PRIMARY KEY,
    label TEXT NOT NULL
);
INSERT INTO plans (code, label) VALUES ('free', 'Free');
INSERT INTO plans (code, label) VALUES ('team', 'Team');

CREATE TABLE users (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    email TEXT
);
INSERT INTO users (id, name, email) VALUES (1, 'Ada', 'ada@example.test');
INSERT INTO users (id, name, email) VALUES (2, 'Bo', 'Bo@Example.test');
INSERT INTO users (id, name, email) VALUES (3, 'Cy', ' cy@example.test ');
INSERT INTO users (id, name, email) VALUES (4, 'Di', NULL);
INSERT INTO users (id, name, email) VALUES (5, 'Bo B', 'bo@example.test');

CREATE TABLE orders (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL,
    amount INTEGER NOT NULL,
    status TEXT NOT NULL,
    note TEXT
);
INSERT INTO orders (id, user_id, amount, status, note) VALUES (101, 1, 12, 'new', NULL);
INSERT INTO orders (id, user_id, amount, status, note) VALUES (102, 2, 7, 'closed', 'paid in cash');
INSERT INTO orders (id, user_id, amount, status, note) VALUES (103, 3, 30, 'shipped', NULL);
INSERT INTO orders (id, user_id, amount, status, note) VALUES (104, 1, 5, 'new', NULL);
INSERT INTO orders (id, user_id, amount, status, note) VALUES (105, 5, 18, 'shipped', NULL);
