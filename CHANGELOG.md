# Changelog

## 2.6 - 2026-12-23

Nothing changes in what pdftunnel does or in how it is set up: a 2.5 `/config` folder works
unchanged, and there is nothing to do but pull. Two changes in how a security fix reaches the
published images.

### Changed
- The workflow *Security updates* also judges a package of which Dependabot's list does not
  say what kind of update it is; a package that another package pulls in is the usual case.
  Until now such a fix always waited for a person. The two versions in Dependabot's message
  now decide: only two plain three-part versions of which the last part grew (1.2.3 to 1.2.4)
  are a patch update. Anything else still waits for a person.

### Fixed
- Every run of the workflow *Security updates* waits its turn. Only one could wait behind the
  run at work, and a newer one took its place: with several pull requests at once, a fix
  could be left unmerged without a word.

## 2.5 - 2026-12-22

A 2.4 `/config` folder works unchanged. Two changes to the panel's forms; nothing changes in
what a visitor is sent for a document that is there.

### Changed
- The form for a new document shows the day, the time and the time zone only while "At a time
  I choose" is the choice. They were always there, under all three choices.

### Removed
- The field "File name the reader sees", from the form for a new document, from a document's
  settings and from the replacement of its file. It read as the name a reader sees, and it
  is only the name a browser saves the file under: the tab of a browser shows the title
  written inside the PDF. That name is now always the uploaded file's own, as it was when
  the field was left empty; a form that still sends the field is not read. `filename` in
  `route.yaml` is unchanged: a name that was typed stays until the file is replaced, and
  the key can be set by hand.

## 2.4 - 2026-12-22

Nothing changes in what pdftunnel does or in how it is set up: a 2.3 `/config` folder works
unchanged.

### Changed
- The image is built on Alpine 3.25 (`python:3.13.18-alpine3.25`); it was 3.24. Python stays
  3.13.18. Alpine 3.24 had no fixed packages for the busybox and musl entries that image
  scanners list; 3.25 brings busybox 1.38.0 and a newer musl. Two entries stay, and neither
  can be fixed here: one in sqlite, for which Alpine has no fixed package yet (Python needs
  that library), and one inside cloudflared, which the image takes from Cloudflare as it is.

### Fixed
- A test of the panel's writer failed now and then: it counted the answers of a second thread
  without waiting for them. No code of the program changed.

## 2.3 - 2026-12-22

A 2.2 `/config` folder works unchanged, and there is nothing to do but pull: no new setting,
no new file, no new mount. Every address that answered before answers after. A document can
now open by itself at a time, the panel checks an address that is typed, and the secret
address is gone. One thing the other way round: a document with a start time is reported as
broken by an older image, so take the time away before going back.

### Added
- A start time for a document: `starts_on` in its `route.yaml`, a moment kept in UTC. Until
  then the document is "not found", exactly as a switched-off one, and is on no list page; at
  the first check after that moment (at most `RELOAD_SECONDS` later, 2 by default) it opens
  and is on the page. The process that serves does it, from the file and the host's clock:
  nothing is written, the documents can stay mounted read-only, and no timer or job is needed.
  A restart changes nothing, and the container's `TZ` plays no part. `enabled: false` still
  means off. Every key is optional as before: a 2.2 folder works unchanged. An image older
  than 2.3 does not know the key and reports such a document as broken.
- In the panel, a new document opens "Now", "At a time I choose" or "Not yet"; the tick
  "Switched on" became that choice. A time is a day and a time as the clock of the person at
  the browser shows them: the page names the browser's time zone, the small script sends its
  name, and the server works out the moment with the time zone data of the image. The page
  then shows the moment again in the browser's zone, worked out by the browser. A document's
  page has the state "Timed", "Switch on now", "Switch off", and a form that sets or changes
  the time, also for a document that is switched off. The action log has a new word,
  `schedule`.
- Refused, with nothing saved: a time that does not exist on the night the clocks go forward,
  a time that comes twice on the night they go back, a time that has passed, a time zone the
  image does not know, and a time without a zone. Without the panel's script the timed choice
  is not offered: nothing is ever read in a zone that was guessed.
- A document with a start time holds its address from the day it has one: a document that is
  being served never loses its address to one that starts later, and a clash shows before
  the time, not at it.
- On a list page ordered `newest` or `oldest`, a document that opened at a set time counts
  from that moment, not from its upload.
- `pdftunnel list` shows such a document as `timed` until its time, `check-config` says
  `starts on` with the time, `/api/status` has a field `starts_on` for every document, and
  the log says when a document's time has come.

### Removed
- The secret address. The panel no longer offers "Make a secret address" for a new document,
  nor "New secret address" on a document's page (`POST /d/<id>/secret`), and the command
  `pdftunnel token` is gone. A document that has such an address is served as before: it is an
  address like any other, and the panel shows it and lets it be changed.

### Changed
- A form of the panel that does not send the new choice (a page that was open before the
  update, a script) is read by its tick "Switched on", as before.
- A new document always gets the address that is typed, and the panel checks it: small
  letters, digits, `-`, `_` and `.`, in parts with `/` between them; no part starts with a
  dot; at most 200 characters; `/` alone stays good. A capital letter, a space, an accent, a
  `%` and every character that cannot be seen are refused, before the file is read. On a
  phone the field no longer starts with a capital letter or corrects what is typed.
- One address, one document: the panel refuses a typed address that any other document of
  that host name has, whether that one is switched on, switched off or broken. Until now only
  a switched-on document held its address.
- Both rules are the panel's, and they are asked of an address that is typed new. Nothing
  changes in `route.yaml` or in what is served: a document keeps the address it has, documents
  that share an address keep working, and their other settings can still be saved.
- The README's two pictures of the panel were taken again.
- The help of `check-config` and `list` says "the unlisted ones too" where it said "the secret
  ones too".
- In the panel's two forms the fold "More options" is gone: the file name the reader sees, how
  the document opens and the video link are plain fields, where the fold was. In the fold they
  were easy to miss.
- The tests now send a forwarded address through the real server with `TRUSTED_PROXIES` set,
  for the panel and for the public side, and the smoke test does so on the built image. Until
  now that rule was only tested on requests made by hand, so a new version of the server
  library could not fail a test there.

## 2.2 - 2026-12-10

Nothing changes in what pdftunnel does or in how it is set up: a 2.1 `/config` folder works
unchanged, and there is nothing to do but pull. This release is about how fixes reach the
published images. From now on the tag `2.1` is no longer rebuilt; `2.2`, `2` and `latest` are.

### Added
- A security fix for a Python package that is a patch update (1.2.3 to 1.2.4) reaches the
  published images by itself: the workflow *Security updates* merges Dependabot's pull request
  against `main` once CI is green, publishes `latest`, `X.Y` and `X`, and merges `main` into
  `develop`. A minor or a major update waits for a person.

### Changed
- Dependabot's weekly pull requests hold the minor and patch updates of one kind; a major
  update comes in a pull request of its own.
- The image carries newer Python packages: `fastapi` 0.165.0, `pydantic` 2.14.4 and `pyyaml`
  6.0.4.

## 2.1 - 2026-12-10

A small release, from a week of running 2.0. Nothing breaks: a 2.0 `/config` folder works
unchanged, and every new key is optional. A `pages.yaml` that uses a new key breaks that host
name's page under a 2.0 image, so pull first, then add the keys.

### Added
- On the list page, a second picture for the dark look: `logo_dark` and a link's `icon_dark` in
  `site/pages.yaml`, both optional. A picture is shown exactly as the file is, so a dark logo
  vanished on the dark background and a white icon on a light button. With `theme: auto` the
  visitor's browser takes the dark file when the device asks for the dark look; `light` shows
  only `logo` and `icon`; `dark` shows the dark ones. `logo` and `icon` are the fallback: a dark
  picture that is not in `site/` is reported and the other one is shown, and a dark key without
  its light one is a problem of the block. The tab's icon stays `logo`.
- `pdftunnel print-page --host <name>` prints a list page as one HTML file that stands alone,
  with its stylesheets and the pictures of `site/` inside it, to look at a page before its host
  name is public: `docker exec pdftunnel pdftunnel print-page --host docs.example.com >
  page.html`. It only reads, starts nothing and opens no port.
- Your own lettering on the pages: `site/` also serves `.woff2` font files, at
  `/_pdftunnel/site/<name>`, for an `@font-face` rule in `custom.css`. The pages'
  `Content-Security-Policy` gains `font-src 'self'`; until now it refused every font. Still
  nothing from another site, and pdftunnel ships no font. A font's name follows the rules of a
  picture's, and neither kind ever leads to the other. No key of `pages.yaml` takes a font.
- The wiki's list page says what a `custom.css` can load (a picture of `site/` behind the page
  already worked in 2.0) and which class names and variables of the list page stay through
  every 2.x version.
- Your own stylesheet may live in `site/custom.css`. `site/` is mounted as a folder, so a file
  that an editor or a deploy replaces is in use at once; `custom.css` in its 2.0 place is a
  file mounted alone, which Docker shows with its old content until a restart. The 2.0 place
  still works and comes first; with both files, `check-config` says that the one in `site/` is
  not used. `site/` never serves a stylesheet.

### Changed
- `check-config` says everything about a list page that is broken: next to the mistake, the
  named pictures that are missing and the colour pairs with low contrast, from what can still
  be read of the block. In 2.0 those lines showed only after the repair, one run later.
- In the panel's "New document" form the address choice opens on "I type the address", which
  now stands first; it opened on the secret address. Sent without an address, the form is
  refused before the file is read, as before.
- The weekly rebuild of the release tags runs on Tuesdays at 04:23 UTC; it was on Mondays.

### Fixed
- `check-config` warned about the colours of a look that the page never shows: the dark ones
  with `theme: light`, the light ones with `theme: dark`.
- The wiki's tables of folders said that the panel reads `custom.css`. It never did: only the
  public container reads it.

## 2.0 - 2026-12-07

A breaking release. A 1.x `/config` folder does not start under it: `pdftunnel migrate`
converts it, and the wiki's Upgrading page gives the steps. Pin a running 1.x container to
`eduonieva/pdftunnel:1.1` before pulling `latest`.

### Breaking
- One folder per document: `routes/<id>/` holds the document's file and its own
  `route.yaml` (host name, address, file, settings). `config.yaml` keeps only the general
  settings. A 1.x `config.yaml` is refused, and its `routes:`, `site.index` and `site.title`
  say where they moved.
- Documents belong to a host name. `config.yaml` lists the public host names under `hosts:`;
  a request under any other name, or for an address no switched-on document has, is "not
  found".
- The index page at `/` is gone; a list page per host name takes its place.
- `listed` now defaults to `false`, and means "on the list page and open to search engines".
  An unlisted document's answers carry `X-Robots-Tag: noindex`; the pages no longer carry a
  robots line.
- `/api/status` lists `documents` (with their `id`, `host` and `error`) in place of `routes`,
  and `config` has `hosts`, `documents`, `broken` and `pages` in place of `routes` and `index`.
- The counters count by document id.
- `check-config`, `list` and `print-config` only read: they no longer create folders or write
  the example `config.yaml`. Only `run` does.
- The image has no `VOLUME` line any more: a forgotten mount shows on the read-only root (`run`
  warns that it cannot create `state/` and keeps the counters in memory) instead of being
  written into an unnamed volume.

### Added
- `pdftunnel migrate --host <name> [--route PATH=HOST ...] [--no-dry-run]` turns a 1.x folder
  into the 2.0 layout. Without `--no-dry-run` it only prints its plan. It copies what 1.x
  served into one folder per document (never a link, never a dotfile, never what a link outside
  `files/` points to), carries the counters over to the new ids, turns the 1.x index page into
  a list page, and keeps `config.v1.yaml` and `state/counters.v1.json` for the way back.
  `files/` is left as it is. It never writes over a backup that is already there, and a
  failure half-way leaves the 1.x `config.yaml` in place and says what to remove.
- `route.yaml` settings: `title`, `description`, `video`, `enabled`, `created`, `updated`.
- A broken document (no `route.yaml`, one that cannot be read as YAML, a rule broken, a host
  name not in `hosts:`, `access: true` without the `access:` settings, an address another
  switched-on document already has) is reported once and left out; every other document keeps
  working.
- A list page per host name, at `/` when no document lives there: a title, a line of text,
  links to the owner's social networks, and one card per listed document. Its texts, colours
  (light, dark or following the device) and links come from `site/pages.yaml`; its pictures
  (a logo, the links' icons, a preview picture) are files the owner puts into `site/`, served
  at `/_pdftunnel/site/<name>`. No JavaScript, nothing loaded from another site, and it looks
  right on old phones. `pdftunnel print-example-pages` prints a commented example.
- A broken `site/pages.yaml` never stops the documents: a broken block is reported and only its
  own page is missing (or keeps its last good version while running).
- `check-config` lists the list pages with their cards, their problems, a named picture that is
  missing, and colour pairs whose contrast is low.
- `pdftunnel list`: the documents as a table, with their state and opens.
- `TUNNEL_MODE=external`: `run` starts no cloudflared and needs no `TUNNEL_TOKEN`; a shared
  connector or a reverse proxy carries the requests in. It then listens on every address by
  default, `/healthz` is healthy while the web server answers, and `/api/status` says
  `"mode": "external"`. pdftunnel opens no connection of its own in this mode, except to fetch
  Cloudflare's keys for a document with `access: true`.
- `TRUSTED_PROXIES` (addresses or networks, separated by commas) and `CLIENT_IP_HEADER`
  (default `x-forwarded-for`): the visitor's address in the logs comes from that header, its
  last value, only when the request comes from a trusted proxy. A network is written under its
  own first address (`172.30.0.0/24`): `172.30.0.7/24` is refused, since it would trust the
  whole network.
- `site.language` (`en` or `es`) for the folder listings, and the `panel:` settings.
- The panel: `pdftunnel admin` is a second process from the same image, with one password. A
  person uploads a PDF from a phone, chooses its settings (title, public name, a typed or a
  secret address, the name the reader sees, description, video, on the list page or not) and
  gets the link; no YAML and nothing to do at Cloudflare. A document can be changed, given a
  new secret address, switched off, and its file replaced without a moment of "not found".
  What is deleted or replaced goes to a trash inside `routes/` for `panel.trash_days` and can
  be brought back. An upload is read as it arrives, never into memory: a file that is not a
  PDF, or is too big, is refused at the byte that shows it. The panel answers only under
  `panel.host`, shows the documents by host name with their links and opens, and keeps a log
  of what was done; in Spanish or English. Every request is checked (host name, method, session, forged requests) and every
  answer carries its own strict headers. It refuses to start without `panel.host`, without a
  password hash, or when `routes/` or `panel/` cannot be written. No tunnel entry may lead to
  its container; HTTPS is the job of whatever stands in front of it.
- The panel's pages are laid out for a phone: a menu of four tabs with the open one marked;
  the documents newest first, each card opening its document and with its own "Copy the link"
  button; the less used settings (the reader's file name, how it opens, the video link) under
  "More options"; on a document's page the state, the opens and the buttons to switch and pin
  right under the link; and a log that says what was done in the panel's language, with the
  document's title. With one name in `hosts:` the forms do not ask for the public name.
- `pdftunnel hash-password` makes the line for `PANEL_PASSWORD_HASH`
  (`scrypt:n=65536,r=8,p=1:<salt>:<hash>`, one word): it asks twice at a silent prompt, or
  reads one line from a pipe. Give it to the panel through `FILE__PANEL_PASSWORD_HASH`.
- `check-config` says what `admin` would refuse to start with.
- The panel ends a request whose body stops arriving: a small form must be whole within 60
  seconds, and an upload may not pause longer than that between two pieces. The answer is
  `408`, the connection is closed and the part file is removed. The server below has no limit
  of its own for a body. A slow upload that keeps arriving is never cut.
- The panel replaces a document's file only when it is stored under a PDF's name. A document
  made by hand may name any file (`file: notes.txt`); a replacement keeps the stored name, and
  the name decides the content type. Such a file is replaced by hand, and its page says so.
- A folder inside a folder document has a listing of its own when the document has
  `listing: true`: a row in the listing above it, and a page at its own address
  (`/docs/manuals/`) with a link back up. In 1.x its files were served and no page showed
  them. The rules for a file hold for the folder: no dot name, no way out of the document's
  folder through a link.
- Pinned cards: in the panel a document that is on a list page can be pinned to its top, up to
  three per page. Pinned cards come first, the one pinned last on top, with a small "Pinned"
  mark; the others follow in the page's order. The pin is the key `pinned` in `route.yaml`.
- The README shows three screenshots: a list page and two pages of the panel, on a phone.
- The wiki has four new pages: the panel, the list page, behind a reverse proxy, and upgrading
  from 1.x.

### Changed
- `docker-compose.yaml` is now the two-container example: the public container with `routes/`
  read-only, and the panel with the password hash as a secret and its port on `127.0.0.1`
  only. Both have a memory limit: 512 MiB and 256 MiB. Its comments give the steps before the
  first start: Docker makes a missing host path as a folder owned by root.
- The README and the wiki are rewritten for 2.0. Two things they said in 1.x were wrong.
  Cloudflare does not cache an address without a file ending, whatever its content type: it
  needs one Cache Rule per host name, and without it `cache.max_age` only reaches the
  visitor's browser. And a revalidation answered `304` is counted as an open.
- A changed `config.yaml` or `site/pages.yaml` is read once two checks in a row see the same
  file, so a tool that replaces the file in steps is never read half-way. An edit arrives in 2
  to 4 seconds.
- A file that was only touched (`touch`, `chmod`, a backup that links it), or an edit that
  changes no setting (a comment), is read again and no longer logged as a reload: the log
  says `reloaded` only when something new is in use.
- Every answer carries `Cache-Control`: "not found", `405`, `416` and errors `no-store`, the
  stylesheets `no-cache` with `304` answers, a folder listing behind Access `private, no-store`.
- Only `GET` and `HEAD` are answered, by the server itself; `HEAD` works wherever `GET` does,
  `/healthz` and `/api/status` included.
- `pdftunnel token` makes 22 characters by default.
- The access log line names the host: `<address> <method> <host><path> <status> <bytes>B
  <time>ms`. It shows the host name in lower case and the path as it came, percent-encoded, so
  an address cannot write a line break into the log. The other log lines that name a request
  write it the same way.
- A header is believed for the visitor's address only when its value is an address. In 1.x
  whatever `Cf-Connecting-Ip` held went into the log.
- `/api/status` has `tunnel.mode` (`builtin` or `external`).
- A document's address holds no control character. 1.x said so and only refused NUL; a tab or a
  line break in a `path` is now a broken document.
- An address that no part of the application takes gets the same plain "Not found" as every
  other one; in 1.x a request target that was not a path got FastAPI's JSON answer.
- A host name written in full, with a dot at its end (`docs.example.com.`), is the same name:
  a request under it is served, and the dot is dropped where a name is written in
  `config.yaml` and `route.yaml`. In 1.x it was a foreign name, "not found". The panel still
  answers under one spelling only.
- The name a reader saves, for a document without `filename`, is the name that was asked. In
  1.x a link made by hand (`now.pdf -> v2.pdf`) gave the name of the file it leads to,
  `v2.pdf`: a name the owner never published.

### Fixed
- Every published image is built without the layer cache. An image published by a push could
  reuse an old `apk upgrade` layer and carry Alpine packages that already had a fix; only the
  Monday rebuild and a run by hand were free of it.
- An address answers under one spelling. In 1.x an encoded tab, carriage return or line break
  in the path was dropped before the address was matched, so `/a%09.pdf` also answered with
  `/a.pdf`; and a file with `?` or `#` in its name, in a folder route, was never found.
- The links of a folder listing are percent-encoded: the link of a file called `p%41.pdf` no
  longer opens `pA.pdf`.
- A symbolic link to a dotfile is no longer served or listed: the rules about names also hold
  for the file a link leads to.
- A file that is removed while it is being asked for answers "not found", not an error.
- A `config.yaml` with a day that does not exist, written without quotes (`2026-02-30`), or
  with very deep nesting is a broken file like any other. In 1.x it ended `run` and
  `check-config` with a traceback, and an edit like that stopped the hot reload for good.
- The hot reload goes on after an error that nothing expected, and the counters are saved at
  the stop whatever happened before.
- A `config.yaml` replaced by a file with the same time and size (`cp -p`, or a prepared file
  moved into place) is read again: the file's change time is looked at too. The same holds for
  `site/pages.yaml` and every `route.yaml`.

## 1.1 - 2026-11-03

### Changed
- The image takes cloudflared from `cloudflare/cloudflared:latest` instead of a pinned tag, so
  every build, the Monday rebuild and a manual run of the Release workflow included, bundles
  the newest cloudflared. The startup log and `/api/status` (`tunnel.cloudflared_version`)
  say which one is running.
- The Alpine packages of the base image are upgraded at build time.
- Dependabot no longer proposes a new minor or major of the Python base image.
- A VEX statement (`.vex/cloudflared.vex.json`) declares CVE-2020-24356 not applicable: the
  advisory is a Windows-only issue fixed in cloudflared 2020.8.1, matched only because
  Cloudflare's build embeds a v0.0.0 pseudo-version. The statement ships inside the image and
  is attached to the published images as an attestation, so Docker Scout files it as an
  exception.

## 1.0 - 2026-11-03

The first release. A rewrite of a one-file nginx and cloudflared container into a tool.

### Added
- Routes in `config.yaml`: a URL path to a file under `config/files`, or to a folder served
  under the path. Only routed files are reachable; dotfiles and symlinks that leave the folder
  are not.
- The right headers for a document: inline or attachment with a chosen name (RFC 5987 for
  accented characters), Range requests, ETag and Last-Modified with 304 answers,
  `Cache-Control` from `cache.max_age`, `nosniff` and a referrer policy.
- Secret links (an unguessable path, `pdftunnel token` prints one), folder listings, an
  optional index page at `/`, and `custom.css` to restyle the pages.
- Cloudflare Access verification per route (`access: true`): the `Cf-Access-Jwt-Assertion`
  token is checked against the team's keys and the application's audience, and the file goes
  out with `private, no-store`.
- cloudflared bundled from its official image and supervised by the application: started
  with the token in its environment, restarted with a backoff when it exits, stopped on
  SIGTERM. The tunnel's connections are read from its log.
- Hot reload of `config.yaml`; a broken edit keeps the previous configuration and is reported
  once in the log and in the status API.
- `/healthz` tied to the tunnel's connection, `/api/status` (bearer token or Access login)
  with every route's size, date, existence and open count, kept in `config/state`.
- The CLI: `run`, `check-config`, `print-config`, `print-example-config`, `token`,
  `healthcheck`.
- The image: Alpine, unprivileged user, no pip; the compose file runs it read-only with every
  capability dropped and no published port. Images for amd64 and arm64 on Docker Hub and
  GHCR, rebuilt weekly.
