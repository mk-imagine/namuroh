-- A placeholder list the public reads serve: not the lottery's games.
create table games (
  id    varchar2(32 char) primary key
          constraint games_id_shape check (regexp_like(id, '^[a-z0-9-]{1,32}$')),
  name  varchar2(100 char) not null,
  price binary_double not null constraint games_price_range check (price between 0 and 100)
);
