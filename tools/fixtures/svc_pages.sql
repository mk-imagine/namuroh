-- The local stack's and the tests' pages, never production's: the migrations
-- seed `about` as a draft; here it is published, so a page can be read
-- signed out, rendered and checked.
update pages set published = true where slug = 'about'
