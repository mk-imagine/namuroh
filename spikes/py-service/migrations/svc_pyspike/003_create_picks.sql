-- A signed-in user's saved placeholders, keyed by namuroh_uid (ADR 0005).
-- The bounds are the contract's NewPick, again in the database.
create table picks (
  id          number(16) generated always as identity primary key,
  namuroh_uid varchar2(36 char) not null,
  game_id     varchar2(32 char) not null
                constraint picks_game_shape check (regexp_like(game_id, '^[a-z0-9-]{1,32}$')),
  label       varchar2(100 char) not null,
  quantity    number(2) not null constraint picks_quantity_range check (quantity between 1 and 10),
  amount      binary_double not null constraint picks_amount_range check (amount between 0.5 and 1000),
  created_at  timestamp with time zone default systimestamp not null
);
