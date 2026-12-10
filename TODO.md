# To do

Work that is decided but not started, and ideas that are not decided. Done items move to
the changelog.

## Next

- Nothing decided yet.

## Ideas

- Other file types than PDF in the panel.
- Folder documents made and filled in the panel.
- Named users, or a second sign-in step.
- A `pdftunnel purge` command that clears one address from Cloudflare's cache, and a
  per-document `max_age`. Both only have an effect once the Cache Rule of the wiki's
  Cloudflare page exists.
- On the list page: cover pictures on the cards (uploaded, or made from the PDF's first
  page); a search box or filters (they need JavaScript); an order set by hand; the
  owner's own fonts; recoloured icons; more than one list page per host name.
- A list of audiences for Cloudflare Access. `access.audience` holds one value, so every host
  name with `access: true` documents must be under the same Access application.
- A time limit for a connection that is opened and never sends its request. The server
  library has none; the panel only ends a request whose body stops arriving. What stands in
  front ends the other wait.
- In the panel's "New document" form, the address choice opens on "I type the address", not
  on "Create a secret address".
- `check-config` says nothing about colours or missing pictures of a list page that is
  broken for another reason. It should print those lines too.
- A way to look at a list page before its host name is public.