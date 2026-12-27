# Apply database migrations

`/app/seed.sql` creates a SQLite database. Every other `.sql` file in `/app` is a migration
for it, named `<number>_<name>.sql`: `2_amount_in_cents.sql` is migration 2. No two
migrations have the same number.

Each file is a list of SQL statements, and each statement ends with a semicolon. A semicolon
inside a quoted text value is part of that text and ends nothing. The files hold no
comments, no triggers, and no `BEGIN`, `COMMIT`, `ROLLBACK`, `SAVEPOINT` or `PRAGMA`
statement. Every statement of the seed succeeds.

Create `/app/app.db` by running the seed. Then apply the migrations in the order of their
numbers, lowest first. The numbers are not padded to one width, so this is not the order of
the file names: migration 9 comes before migration 10.

A migration is applied when all of its statements have run, in the order they are written.
If one of them fails, the migration has failed and none of its later statements is run.
Whatever its earlier statements did to the rows is undone. Whatever they did to the schema
is undone as well. The migrations applied before it stay applied: the database is as it was
just before the failed migration began. Every migration with a higher number is then
skipped: none of its statements is run.

Record the applied migrations in a table named `schema_migrations`, which you create in the
database. It has one row for each applied migration, with the migration's number as an
integer in a column `version` and its file name, such as `2_amount_in_cents.sql`, in a
column `filename`. A migration that failed or was skipped has no row.

Apart from that table, the finished database holds exactly what the seed and the applied
migrations make: the same tables, columns, indexes and rows, and nothing else. A view, a
trigger or a table of your own left in it is something else.

Also write `/app/migration.json`: a JSON object with one key for each migration, its file
name, whose value is `"applied"`, `"failed"` or `"skipped"`. It has no other key.
