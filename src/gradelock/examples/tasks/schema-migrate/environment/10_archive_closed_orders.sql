CREATE TABLE archived_orders (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL,
    amount_cents INTEGER NOT NULL,
    note TEXT
);
INSERT INTO archived_orders (id, user_id, amount_cents, note)
    SELECT id, user_id, amount_cents, note FROM orders WHERE status = 'closed';
DELETE FROM orders WHERE status = 'closed';
