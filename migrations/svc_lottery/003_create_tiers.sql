-- A version's prize tiers: the match, 0 to 5 whites with or without the
-- special number, its rank, and its national fixed prize. Rank 1 is the
-- jackpot, the one tier with no amount: every rank after it has one. A
-- version has each rank once, so one jackpot.
-- "is not null" is said because a check accepts NULL: without it, a lower
-- tier with no prize would pass, as rank > 1 and NULL is NULL, not false.
create table tiers (
  version_id  number(9) not null constraint tiers_version references rule_versions,
  white       number(2) not null constraint tiers_white_range check (white between 0 and 5),
  special     number(1) not null constraint tiers_special_range check (special between 0 and 1),
  rank        number(2) not null,
  prize_cents number(15),
  constraint tiers_pk primary key (version_id, white, special),
  constraint tiers_rank_once unique (version_id, rank),
  constraint tiers_rank_prize
    check ((rank = 1 and prize_cents is null)
           or (rank > 1 and prize_cents is not null and prize_cents > 0))
);
