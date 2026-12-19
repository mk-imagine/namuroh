-- Reads are newest first, paged by (time, id); the cleanup deletes by time.
create index quakes_time on quakes (time_ms, id);
