-- California's stopgap (ADR 0025, section 5; ADR 0021, "The state row"): one
-- row, what the job knows about its last runs, so a restart, a deploy or a
-- second instance never asks the source again early. The job locks it for
-- every write (SELECT ... FOR UPDATE NOWAIT).
--   tried_ms       the last run's start, written before its first request:
--                  whether the next is due is counted from it, whatever
--                  became of this one
--   checked_ms     the last run that read a coming draw's jackpot for every
--                  game: the stale alarm's clock
--   failures       failed runs in a row: a network failure, or a 5xx
--   last_error     the last failure's reason, for whoever looks
--   stopped_ms,    when it stopped, at a refusal, a block or an answer that
--   stopped_why    failed validation, and at which. Both are set or neither.
--                  Only a person clears them (deploy/README.md)
-- No etag, last_modified or generated_ms: the source sends none of them.
create table feed_state (
  source      varchar2(32 char) constraint feed_state_pk primary key
                constraint feed_state_source_shape
                  check (regexp_like(source, '^[a-z0-9_]{1,32}$') and instr(source, chr(10)) = 0),
  tried_ms    number(15),
  checked_ms  number(15),
  failures    number(9) default 0 not null constraint feed_state_failures_range check (failures >= 0),
  last_error  varchar2(400 char),
  stopped_ms  number(15),
  stopped_why varchar2(400 char),
  constraint feed_state_stopped_whole
    check ((stopped_ms is null and stopped_why is null) or (stopped_ms is not null and stopped_why is not null))
);
