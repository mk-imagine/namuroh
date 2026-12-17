-- A first page, published, so the site has one to serve before the admin
-- area can write any (Stage 2's first slice). Placeholder text, replaced
-- through the admin area once it edits pages. Its headings start at #, the
-- page's first section: the title is the page's h1, so # renders as h2.
insert into pages (slug, title, description, markdown, published)
values (
  'about',
  'About',
  'namuroh: a personal site, and services in several languages.',
  'This site is being built. Its pages arrive here as they are written.

# What is here

- **Pages** like this one, written in Markdown.
- Small demonstrations, each a service of its own.
',
  true
);
