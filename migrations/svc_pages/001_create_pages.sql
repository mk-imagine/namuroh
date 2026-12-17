-- The site's pages, as Markdown (Phase 2, Stage 2; ADR 0019). The slug is the
-- page's address, /{slug}: the contract's Slug pattern, checked here too, so
-- no row can hold an address the app's server couldn't serve. The reserved
-- slugs are the contract's alone (contracts/pages), checked by the service,
-- since that list grows with the app's routes. A draft (published false) is
-- never served to the public.
create table pages (
  slug        varchar2(64 char) primary key
                constraint pages_slug_shape check (regexp_like(slug, '^[a-z0-9]+(-[a-z0-9]+)*$')),
  title       varchar2(200 char) not null,
  description varchar2(300 char) not null,
  markdown    clob not null,
  published   boolean default false not null,
  created_at  timestamp with time zone default systimestamp not null,
  updated_at  timestamp with time zone default systimestamp not null
);
