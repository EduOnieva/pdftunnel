# To do

Work that is decided but not started, and ideas that are not decided. Done items move to
the changelog.

## Next

- Nothing decided yet.

## Left out of 2.0 on purpose

- Other file types than PDF in the panel.
- Folder documents made and filled in the panel.
- Named users, or a second sign-in step.
- A `pdftunnel purge` command that clears one address from Cloudflare's cache, and a
  per-document `max_age`. Both only have an effect once the Cache Rule of the wiki's
  Cloudflare page exists.
- A screenshot of the panel and of a list page in the README.
- On the list page: cover pictures on the cards (uploaded, or made from the PDF's first
  page); a search box or filters (they need JavaScript); an order set by hand, or pinned
  cards; the owner's own fonts; recoloured icons; more than one list page per host name.
- A list of audiences for Cloudflare Access. `access.audience` holds one value, so every host
  name with `access: true` documents must be under the same Access application.
