ALTER TABLE orders RENAME COLUMN amount TO amount_cents;
UPDATE orders SET amount_cents = amount_cents * 100;
