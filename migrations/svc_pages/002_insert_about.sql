-- A first page, a draft: placeholder text, replaced through the admin area
-- once it edits pages. Production publishes nothing until a page is real and
-- pre-rendered (Stage 2's third slice); the local stack and the tests publish
-- it with tools/fixtures/, which no release holds. apply-check fails if these
-- migrations leave a page published. Its headings start at #, the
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
  false
);
