-- GET /notes reads one user's newest notes first.
create index notes_owner_created on notes (owner_uid, created_at desc, id desc);
