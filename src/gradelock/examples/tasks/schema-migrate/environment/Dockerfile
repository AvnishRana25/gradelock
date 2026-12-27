FROM python:3.13-slim-bookworm
WORKDIR /app
COPY seed.sql /app/seed.sql
COPY 2_amount_in_cents.sql /app/2_amount_in_cents.sql
COPY 5_normalise_emails.sql /app/5_normalise_emails.sql
COPY 9_close_shipped_orders.sql /app/9_close_shipped_orders.sql
COPY 10_archive_closed_orders.sql /app/10_archive_closed_orders.sql
COPY 11_unique_emails.sql /app/11_unique_emails.sql
COPY 12_last_login.sql /app/12_last_login.sql
