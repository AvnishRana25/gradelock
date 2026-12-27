UPDATE orders SET note = 'closed; was shipped' WHERE status = 'shipped';
UPDATE orders SET status = 'closed' WHERE status = 'shipped';
CREATE INDEX orders_by_status ON orders (status);
