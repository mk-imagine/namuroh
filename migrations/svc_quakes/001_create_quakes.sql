-- Earthquakes from USGS's feed (Stage 3, ADR 0021), one row per USGS event
-- ID, as USGS last described it. The job upserts each good fetch's features
-- by ID and then deletes rows older than 30 days, in one transaction; a
-- failed fetch changes nothing. Times are milliseconds since the epoch, as
-- USGS sends them. Coordinates and magnitudes are binary doubles, so the
-- number read back is the one USGS sent, bit for bit; the bounds are the
-- feed schema's (services/quakes/feed.schema.json) and the contract's.
create table quakes (
  id         varchar2(64 char) primary key
               constraint quakes_id_shape check (regexp_like(id, '^[A-Za-z0-9_-]{1,64}$')),
  time_ms    number(15) not null,
  updated_ms number(15) not null,
  mag        binary_double constraint quakes_mag_range check (mag between -2 and 10),
  mag_type   varchar2(20 char),
  place      varchar2(400 char),
  lon        binary_double not null constraint quakes_lon_range check (lon between -180 and 180),
  lat        binary_double not null constraint quakes_lat_range check (lat between -90 and 90),
  depth_km   binary_double not null,
  url        varchar2(400 char) not null
);
