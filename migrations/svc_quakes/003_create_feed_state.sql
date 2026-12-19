-- One row per source (ADR 0021, "The state row"): what the job knows about
-- its last runs, read with every list, so "as of" survives restarts and
-- holds across instances. The job locks it for every write (SELECT ... FOR
-- UPDATE NOWAIT), so a second instance skips instead of writing twice.
--   checked_ms     the data last confirmed current: a good fetch, or a 304;
--                  reads return it as as_of
--   fetched_ms     the last good fetch with a body
--   generated_ms   the source's own time for it (USGS's metadata.generated)
--   last_modified, etag   for the next conditional request
--   failures       failed runs in a row, of any kind
--   invalid        runs in a row whose body failed validation: the alarm
--                  fires at 3 (the source changed its format). Only a good
--                  fetch or a 304 resets it; a network failure between two
--                  leaves it as it is
--   last_error     the last failure's reason, for whoever looks
create table feed_state (
  source        varchar2(32 char) primary key
                  constraint feed_state_source_shape check (regexp_like(source, '^[a-z0-9_]+$')),
  checked_ms    number(15),
  fetched_ms    number(15),
  generated_ms  number(15),
  last_modified varchar2(64 char),
  etag          varchar2(200 char),
  failures      number(9) default 0 not null,
  invalid       number(9) default 0 not null,
  last_error    varchar2(400 char)
);
