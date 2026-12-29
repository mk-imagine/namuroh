-- The lottery calculator's games (Stage 4, ADR 0025): Powerball and Mega
-- Millions. Every row of this schema's seven tables is a rule or a tax
-- figure, entered by hand in a migration with its source; the service only
-- reads them (008 to 014). The ID is a part of the service's paths, so it
-- takes the contract's names: 1 to 32 lowercase letters, digits and hyphens.
-- instr, because Oracle's $ also matches before a final newline.
create table games (
  game_id varchar2(32 char) constraint games_pk primary key
            constraint games_game_id_shape
              check (regexp_like(game_id, '^[a-z0-9-]{1,32}$') and instr(game_id, chr(10)) = 0),
  name    varchar2(100 char) not null
);
