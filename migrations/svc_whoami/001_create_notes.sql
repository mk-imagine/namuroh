-- Each user's notes, keyed by their namuroh_uid (ADR 0005), never by the
-- sign-in provider's ID.
create table notes (
  id         number generated always as identity primary key,
  owner_uid  varchar2(36 char) not null,
  text       varchar2(1000 char) not null,
  created_at timestamp with time zone default systimestamp not null
);
