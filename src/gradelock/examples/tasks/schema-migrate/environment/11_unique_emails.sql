CREATE TABLE email_log (
    user_id INTEGER NOT NULL,
    note TEXT NOT NULL
);
INSERT INTO email_log (user_id, note)
    SELECT id, 'had no address' FROM users WHERE email IS NULL;
DELETE FROM users WHERE email IS NULL;
CREATE UNIQUE INDEX users_email ON users (email);
UPDATE users SET name = name || ' (verified)';
