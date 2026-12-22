# Configuration

Four sources:

- environment variables, for the process and the secrets;
- `config.yaml`, the general settings;
- one `route.yaml` per document, in its own folder under `routes/`;
- `site/pages.yaml`, the list pages ([[The list page]]).

## How fast an edit arrives, and what a broken one does

The files are checked every `RELOAD_SECONDS` (2 by default).

- A new or changed **document** is in use within 2 seconds.
- A changed **`config.yaml`** or **`pages.yaml`** is in use 2 to 4 seconds after it was saved:
  it is read once two checks in a row see the same file. Tools replace a file in steps (git
  deletes it, creates it, then writes into it), and a check can fall between two of them; a
  file that is missing, empty or half-written at one check changes nothing.
- A broken `config.yaml` at startup is a refusal with exit code 2 and the problems one per
  line, each with its place: `hosts[1]: must be a host name ...`. While running, a broken
  edit keeps the last good configuration and is reported once in the log (`config.yaml not
  reloaded, keeping the previous one: ...`) and in `/api/status` under `config.error`.
- A broken **document** is never a refusal: it is reported once (`routes/<id> is broken:
  ...`), it is "not found", and every other document keeps working.
- A broken **list page** is never a refusal either: only that host name's page is missing, or
  keeps its last good version while running.

`pdftunnel check-config` validates everything and lists the documents and the list pages;
`pdftunnel list` shows the documents as a table; `pdftunnel print-config` shows the general
settings in use. `check-config` and `list` print every address, the unlisted ones too.

## Environment variables

| Variable | Read by | Default | Detail |
|---|---|---|---|
| `TUNNEL_MODE` | `run` | `builtin` | `builtin`: `run` starts and supervises its own cloudflared. `external`: no cloudflared; see [[Behind a reverse proxy]] |
| `TUNNEL_TOKEN` | `run` | | The tunnel's token. Required in `builtin` mode; not used in `external` mode. Blank counts as unset |
| `PANEL_PASSWORD_HASH` | `admin` | | The line `pdftunnel hash-password` prints. Required by `admin`. Use `FILE__PANEL_PASSWORD_HASH` |
| `TRUSTED_PROXIES` | both | empty | Addresses or networks, with commas: `172.30.0.2, 10.0.0.0/8`. Plain text, not JSON. A network is written under its own first address: `172.30.0.7/24` is refused |
| `CLIENT_IP_HEADER` | both | `x-forwarded-for` | The header that carries the visitor's address. Believed only from `TRUSTED_PROXIES`, and only its last value |
| `API_TOKEN` | `run` | | Enables `/api/status`; the caller sends `Authorization: Bearer <token>` |
| `TZ` | both | `Etc/UTC` | IANA name; timestamps in the log |
| `LOG_LEVEL` | both | `INFO` | `DEBUG` adds who opened an Access document and the health checks |
| `WEB_BIND` | both | `127.0.0.1` for `run` in `builtin` mode, otherwise `0.0.0.0` | The address the server listens on. `0.0.0.0` is an address to listen on, not one to connect to |
| `WEB_PORT` | both | `8080` | |
| `RELOAD_SECONDS` | both | `2` | How often the files are checked |
| `CONFIG_DIR` | both | `/config` | Where the folder is mounted. Change the mounts, not this |
| `CLOUDFLARED_BIN` | `run` | `/usr/local/bin/cloudflared` | For the test suite |
| `FILE__<VAR>` | both | | Read `<VAR>` from the named file, white space around it removed. Wins over a plain `<VAR>` |

Each container has its own environment, so each can have its own `TRUSTED_PROXIES` and
`CLIENT_IP_HEADER`.

## config.yaml

```yaml
hosts:
  - docs.example.com
  - catalogue.example.org
site:
  language: en
cache:
  max_age: 300
access:
  team_domain:
  audience:
panel:
  host: files.example.com
  language: es
  upload_max_mb: 100
  trash_days: 30
  session_days: 7
```

`pdftunnel print-example-config` prints a commented version. The panel never writes this
file.

| Key | Default | Detail |
|---|---|---|
| `hosts` | empty | The public host names, lower case, without scheme, port or path. A request under any other name is "not found". An empty list is valid and serves nothing. No wildcards. A name with other letters is written in its `xn--` form, which is what a browser sends. `localhost` and an IPv4 address are fine for a local try |
| `site.language` | `en` | `en` or `es`: the language of the folder listings, and the default for the list pages |
| `cache.max_age` | `300` | Seconds in `Cache-Control: public, max-age=N` for files. `0` sends `no-cache`. See [[Cloudflare]] for what it reaches |
| `access.team_domain` | | `myteam.cloudflareaccess.com`, or just `myteam` |
| `access.audience` | | The Access application's AUD tag |
| `panel.host` | | The one name the panel answers to. Required by `admin`. It may carry a port for a local try (`localhost:8081`) and must not be one of `hosts:` |
| `panel.language` | `es` | `es` or `en`: the language the panel opens in |
| `panel.upload_max_mb` | `100` | 1 to 2000 |
| `panel.trash_days` | `30` | 0 to 365. Days a deleted document or a replaced file is kept; 0 keeps nothing |
| `panel.session_days` | `7` | 1 to 90. Days a sign-in lasts |

A 1.x file is refused, and its keys say where they moved: `routes:` to
`routes/<id>/route.yaml`, `site.index` and `site.title` to `site/pages.yaml`
([[Upgrading]]).

## A document: `routes/<id>/route.yaml`

```
config/routes/
  price-list-k3f9/
    route.yaml
    price-list.pdf
```

The folder's name is the document's **id**: a readable part, a hyphen and 4 characters from
`a-z0-9`, all in lower case (`price-list-k3f9`, `catalogue-2027`). The id never changes; the
address can. A folder whose name does not look like that is ignored with one warning in the
log. Folders whose name starts with a dot (`.incoming`, `.trash`) are never documents.

```yaml
host: docs.example.com
path: /price-list
file: price-list.pdf
filename: "Price list 2027.pdf"
disposition: inline
title: Price list
description: "Valid until June."
video: https://video.example/watch/abc
listed: false
enabled: true
starts_on: "2027-01-07T08:00:00Z"
access: false
created: "2026-12-03T10:12:00Z"
updated: "2026-12-03T10:12:00Z"
pinned: "2026-12-06T19:00:00Z"
```

| Key | Required | Detail |
|---|---|---|
| `host` | yes | One of `hosts:` |
| `path` | yes | The address under that host. Starts with `/`; no `..`, `.`, empty parts, `?`, `#` or control characters. `/healthz`, `/api`, `/_pdftunnel` and anything under them are reserved |
| `file` | one of the two | A file in this folder: a plain name, no slash, no dot at the start |
| `dir` | one of the two | A folder in this folder: a **folder document**. Every regular file in it is served at `path` + its name, sub-folders included; dotfiles never |
| `listing` | | Folder documents only. `true`: the folder's own address answers a list of its files and folders. Each folder inside has a list of its own at its address (`/docs/manuals/`, with the slash), with a link back up |
| `filename` | | The name the reader sees and saves. Default: the name that was asked, which is `file` as it is written, or the last part of the address under a folder document |
| `disposition` | | `inline` (default): the browser opens it. `attachment`: the browser saves it |
| `title` | | The label in the panel and on the list page, 1 to 120 characters. Default: `filename`, then the file's name; for a folder document its address |
| `description` | | One line of up to 200 characters, under the title on the list page |
| `video` | | An `https://` address, shown as a link on the document's card |
| `listed` | | `true`: on its host name's list page, and open to search engines. `false` (default): on no page, and its answers carry `X-Robots-Tag: noindex`. A folder document needs `listing: true` as well to be on the list page |
| `enabled` | | `false`: "not found"; nothing is deleted. Default `true` |
| `starts_on` | | A moment, kept in UTC: the document is "not found" until then, and opens by itself at the first check after it (at most `RELOAD_SECONDS` later, 2 by default). No key: no waiting. `enabled: false` still means off. It takes what `created` takes; a value that is not a time is a broken document. Since 2.3 |
| `access` | | `true`: served only with a valid Cloudflare Access token, and sent with `Cache-Control: private, no-store`. Needs the `access:` settings. By hand only |
| `created`, `updated` | | Written by the panel. A time with or without quotes; a day alone is that day at 00:00 UTC. A hand-made file needs none |
| `pinned` | | The time at which the document was pinned to the top of its list page; written by the panel's button "Pin to the top". No key: not pinned. Pinned cards come first, the one pinned last on top. The panel allows three per list page; a hand-made file may pin more |

Notes:

- **A document with `starts_on`** is opened by the process that serves, from the file and the
  host's clock: nothing is written at that moment, and a restart changes nothing. The
  container's `TZ` plays no part. Until its time it is a switched-off document for every
  visitor, and it already holds its address: of two documents made by hand on one address,
  the one without `starts_on` keeps it, then the one with the earlier time, then the id that
  sorts first. An image older than 2.3 does not know the key and reports such a document as
  broken.
- **A name with a dot at its end** (`docs.example.com.`) is the same name written in full. A
  request under it is served like one without the dot, and the dot is dropped where a name is
  written here and in `config.yaml`. The panel is stricter: it answers under one spelling.
- **The longest address owns its part.** With folder documents at `/docs/` and at
  `/docs/private/`, everything under `/docs/private/` belongs to the second one, also while
  its folder is missing: the answer is then "not found", never a file of the first one.
- **A backslash in an address** works under its encoded form: the link of `path: /a\b` is
  `/a%5Cb`, and that is what the panel shows. A browser turns a backslash that is typed into
  a slash.
- **The same address twice.** Only documents that are switched on compete for an address. Of
  two with the same `host` and `path`, the one whose id sorts first is served and the other is
  reported as broken; with `starts_on`, the note above says who comes first. The panel never
  makes such a clash, and since 2.3 it gives no document an address that another one has,
  switched on or off ([[The panel]]). By hand it can still be done.
- **A missing file is not a broken document.** The address is "not found" until the file is
  there, and nothing has to be reloaded when it arrives. `check-config`, `list` and the status
  API say that it is missing.
- **Links made by hand** are followed only inside the document's own folder, and never to a
  dotfile or to `route.yaml`. The reader saves the name that was asked, not the name of the
  file the link leads to: with `now.pdf -> v2.pdf`, a reader of `now.pdf` saves `now.pdf`.
  The content type goes by the file that is sent. A link to a folder is listed only when it
  leads to another folder inside the document's folder of files.
- **The panel rewrites the file** when it saves a document: comments in a hand-made
  `route.yaml` are lost then.
- **`X-Robots-Tag: noindex`** is a request to search engines to leave a document out. It is
  not a lock: AI crawlers and anyone with the link are handled at Cloudflare, or not at all.

## The pages' looks

Folder listings load `/_pdftunnel/app.css`, list pages `/_pdftunnel/page.css`. If
`config/custom.css` exists, or else `config/site/custom.css` (since 2.1), it is loaded after
either. The two kinds of pages have different
markup and different variable names: listings use `--bg`, `--fg`, `--muted`, `--card`,
`--line`, `--accent`; list pages get their colours from `pages.yaml`. A `custom.css` written
for the 1.x pages has rules for `main` and `h1` that now also hit a list page: check it.
