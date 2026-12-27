ALTER TABLE users ADD COLUMN last_login TEXT;
UPDATE users SET last_login = 'never';
