# pdftunnel

Publish PDFs from a folder through a Cloudflare Tunnel, with a small panel to upload them.
Source, releases and changelog: https://github.com/EduOnieva/pdftunnel.
The [wiki](https://github.com/EduOnieva/pdftunnel/wiki) has the longer guides: the Cloudflare
side step by step, every setting, the panel, the list page, troubleshooting, the API.

A person without technical knowledge opens the panel on a phone, uploads a PDF, and gets a
link: `https://docs.example.com/price-list`. No YAML to edit and nothing to do at Cloudflare.
Your server publishes nothing on the LAN or the internet; cloudflared connects out to
Cloudflare, and Cloudflare serves the visitors, with HTTPS and its cache in front.

- **One folder per document.** Each document has its own folder under `config/routes/`, with
  its file and a small `route.yaml`. Only the file a document names is reachable; the old
  version next to it, the draft, the dotfile: all "not found".
- **A panel with one password.** Upload, change the settings, replace the file, switch a
  document off, delete it and bring it back from the trash. It is a second container, and no
  tunnel entry leads to it.
- **Several host names.** `config.yaml` lists the public host names; each document belongs to
  one. A tunnel entry at Cloudflare is made once per host name; a new document needs nothing
  there.
- **A list page per host name.** A page at `/` that shows the documents you tick as cards,
  with your title, colours and links, and up to three of them pinned on top. A light and a
  dark look, each with its own logo and icons if you give them, and your own stylesheet with
  your own font and a picture behind the page. No JavaScript, nothing loaded from another
  site.
- **Open at a time.** Upload a document ahead and choose the day and the time it opens, on
  your own clock. The public side switches it on by itself; until then it is "not found".
- **Listed or not.** A document that is not on a list page is reached by its link alone, and
  asks search engines to stay away.
- **The right headers.** PDFs open in the browser under the name you choose, accents
  included; Range requests for the viewer, `ETag` and `Last-Modified`, and a `Cache-Control`
  on every answer.
- **With or without its own connector.** By default the container runs cloudflared itself.
  With one setting it runs without it, behind a shared connector or a reverse proxy.
- **Cloudflare Access aware.** A document with `access: true` is served only with a valid
  Access login: the token Cloudflare adds to the request is verified against your team's keys.
- **Safe defaults.** Unprivileged user, read-only containers, no capabilities, the public side
  can only read the documents, secrets come from the environment or a file, no pip in the
  image.

<p>
  <img src="https://raw.githubusercontent.com/EduOnieva/pdftunnel/main/docs/screenshots/list-page.png" width="250" alt="A list page on a phone: a logo, a title, three links, and three cards, the first one pinned">
  <img src="https://raw.githubusercontent.com/EduOnieva/pdftunnel/main/docs/screenshots/panel-documents.png" width="250" alt="The panel on a phone: a menu of four tabs, and the documents of one host name, newest first, each with its link, its state, its opens and a button to copy the link; the first one is timed, with the day and the time it opens">
  <img src="https://raw.githubusercontent.com/EduOnieva/pdftunnel/main/docs/screenshots/panel-new.png" width="250" alt="The panel's form for a new document: title, address, a short description, on the list page or not, and when it opens: now, at a time, or not yet">
</p>

A list page, the panel's documents, and the form for a new one, on a phone. The names and
pictures are made up.

## Quick start

1. **Create the tunnel.** In [Zero Trust](https://one.dash.cloudflare.com/), *Networking* >
   *Tunnels* > *Create a tunnel*, type *Cloudflared*, give it a name. Copy the token from the
   install command (the long string after `--token`). On the tunnel's *Routes* tab add a
   *Published application* for each host name you want: path **empty**, service URL
   `http://localhost:8080`. Older screens call this a *Public hostname*.

2. **Make the folders, the settings and the password**, as the user the containers run as
   (uid 1000 unless you set `user:`):

   ```bash
   mkdir -p pdftunnel/config/{routes,site,state,panel} && cd pdftunnel
   curl -fsSLO https://raw.githubusercontent.com/EduOnieva/pdftunnel/main/docker-compose.yaml
   docker run --rm eduonieva/pdftunnel print-example-config > config/config.yaml
   printf 'TUNNEL_TOKEN=%s\n' 'eyJ...' > .env
   docker run --rm -it eduonieva/pdftunnel hash-password
   ```

   The last command asks for the panel's password twice and prints one line that starts with
   `scrypt:`. Save that line as the file `panel_password_hash`.

3. **Name your host names** in `config/config.yaml`:

   ```yaml
   hosts:
     - docs.example.com
   panel:
     host: files.example.com     # the one name the panel answers to
   ```

4. `docker compose up -d`. Put an HTTPS proxy on a private network in front of the panel's
   port (the wiki's [The panel](https://github.com/EduOnieva/pdftunnel/wiki/The-panel) page
   says why and how), open it, sign in, and upload the first PDF. Its page shows the link.

Without the panel it works too: one container, `./config:/config`, and documents made by hand.

## A document

```
config/routes/
  price-list-k3f9/           the id: a readable part, a hyphen, 4 characters. It never changes
    route.yaml
    price-list.pdf
```

```yaml
host: docs.example.com       # one of config.yaml's hosts
path: /price-list            # the address under that host
file: price-list.pdf         # the file in this folder
filename: "Price list 2027.pdf"   # the name the reader sees and saves
disposition: inline          # inline (open in the browser) | attachment (download)
title: Price list            # the label in the panel and on the list page
description: "Valid until June."  # one line under the title on the list page
video: https://video.example/watch/abc   # a link on the document's card
listed: false                # true: on the list page, and open to search engines
enabled: true                # false: "not found", nothing is deleted
starts_on: "2027-01-07T08:00:00Z"   # optional: "not found" until this moment, then it opens by itself
access: false                # true: only with a valid Cloudflare Access login
```

- The panel writes these files; you can also make them by hand. A broken one is reported and
  left out, and every other document keeps working.
- A **folder document** (`dir: files` in place of `file:`) serves every file you drop into
  `routes/<id>/files/` under its address, at once, with an optional file list
  (`listing: true`). The panel shows such a document and can switch it off or delete it, but
  it is made and filled by hand.
- `/healthz`, `/api/...` and `/_pdftunnel/...` belong to the application and cannot be
  addresses.
- A file that is not there yet is "not found" until it arrives; nothing has to be reloaded.

## Configuration

Settings come from three places: the environment for the process and the secrets,
`config.yaml` for the general settings, and `site/pages.yaml` for the list pages. A changed
`config.yaml` or `pages.yaml` is in use 2 to 4 seconds after it was saved; a new or changed
document within 2. A broken edit is reported and the last good state stays; at startup a
broken `config.yaml` is a refusal, a broken document or list page is not. Every key is in the
wiki's [Configuration](https://github.com/EduOnieva/pdftunnel/wiki/Configuration) page.

### Environment variables

| Variable | Read by | Default | Detail |
|---|---|---|---|
| `TUNNEL_MODE` | public | `builtin` | `builtin`: runs its own cloudflared. `external`: none; a shared connector or a reverse proxy carries the requests in |
| `TUNNEL_TOKEN` | public | | The tunnel's token. Required in `builtin` mode |
| `PANEL_PASSWORD_HASH` | panel | | The line `pdftunnel hash-password` prints. Use `FILE__PANEL_PASSWORD_HASH` |
| `TRUSTED_PROXIES` | both | | Addresses or networks of the proxies in front, with commas. The visitor's address is then read from `CLIENT_IP_HEADER` |
| `CLIENT_IP_HEADER` | both | `x-forwarded-for` | The header a trusted proxy writes the visitor's address into; its last value counts |
| `API_TOKEN` | public | | Bearer token that enables `/api/status` |
| `TZ` | both | `Etc/UTC` | Timestamps in the log |
| `LOG_LEVEL` | both | `INFO` | `DEBUG` \| `INFO` \| `WARNING` \| `ERROR` |
| `WEB_BIND` | both | `127.0.0.1` for the public side with its own connector, otherwise `0.0.0.0` | The address the server listens on |
| `WEB_PORT` | both | `8080` | |
| `RELOAD_SECONDS` | both | `2` | How often the files are checked |
| `FILE__<VAR>` | both | | Read `<VAR>` from a file instead, e.g. `FILE__TUNNEL_TOKEN=/run/secrets/tunnel_token` |

A value in `environment:` is readable by anyone who can run `docker inspect`. The `FILE__`
form, with a file declared under Compose's `secrets:`, keeps a secret out of it.

### config.yaml

```yaml
hosts:                # the public host names. A request under any other name is "not found"
  - docs.example.com
site:
  language: en        # en | es: the language of the public pages
cache:
  max_age: 300        # seconds browsers and Cloudflare may cache a file. 0 disables caching
access:               # only for documents with access: true
  team_domain: myteam.cloudflareaccess.com
  audience: "<the Access application's AUD tag>"
panel:                # only read by the panel
  host: files.example.com
  language: es        # es | en: the language the panel opens in
  upload_max_mb: 100
  trash_days: 30      # days a deleted document or a replaced file is kept. 0: none
  session_days: 7     # days a sign-in lasts
```

## The panel

`pdftunnel admin`, the same image with `command: ["admin"]`. One password, no users. It
answers only under `panel.host`, speaks plain HTTP, and must sit behind an HTTPS proxy on a
private network: **no tunnel entry may lead to its container**. Uploads are read as they
arrive and never held in memory; what is deleted or replaced goes to a trash for
`panel.trash_days`. The wiki's [The panel](https://github.com/EduOnieva/pdftunnel/wiki/The-panel)
page has the password, the mounts, the trash, the log and how to end every session.

## The list page

A host name with a block in `config/site/pages.yaml` gets a page at `/` that shows its
listed documents as cards. `pdftunnel print-example-pages` prints a commented example with
every key, and `pdftunnel print-page --host <name> > page.html` prints a page as one file, to
look at it before its host name is public. The wiki's
[The list page](https://github.com/EduOnieva/pdftunnel/wiki/The-list-page) page has the rest:
where your pictures go (pdftunnel ships no logos of social networks), a second picture for
the dark look, and what your own stylesheet can do, with fonts and pictures from `site/`.

## Cloudflare

- **The tunnel entry.** One per host name, path empty, service `http://localhost:8080`.
  cloudflared and the server share the container's loopback; no port is published.
- **The cache: the ending of the address decides.** Cloudflare caches by the file ending of
  the URL, not by the content type. `/price-list.pdf` is cached; `/price-list` is not, and
  shows `cf-cache-status: DYNAMIC`. One **Cache Rule** per host name makes every address
  eligible. Without that rule `cache.max_age` only reaches the visitor's browser, and "purge
  the URL" does nothing. The wiki's
  [Cloudflare](https://github.com/EduOnieva/pdftunnel/wiki/Cloudflare) page gives the rule.
- **After replacing a file** with the rule on, Cloudflare may show the old one for up to
  `max_age` seconds. Purge the URL in the dashboard to be immediate.
- **Access.** For a document that must sit behind a login, create an Access application for
  the host name, copy its *Application Audience (AUD) Tag* into `access.audience`, your team
  domain into `access.team_domain`, and write `access: true` into the document's `route.yaml`
  by hand. Cloudflare enforces the login; pdftunnel verifies the token it adds to each
  request, so the file is not served if the policy is missing or the container is reached
  another way.

## Endpoints

| Endpoint | What it does |
|---|---|
| `GET /healthz` | 200 while the tunnel is connected (in `external` mode: while the server answers), 503 with the state otherwise. Docker's HEALTHCHECK |
| `GET /api/status` | Version, tunnel state, the host names, and every document with its size, date and opens; needs `Authorization: Bearer <API_TOKEN>` or a Cloudflare Access login |
| `GET /` | A host name's list page, when it has one and no document lives at `/` |
| `GET /_pdftunnel/...` | The pages' stylesheets, your `custom.css`, and the pictures and fonts of `site/` |

Only `GET` and `HEAD` are answered. An **open** is a request for the whole file that reached
pdftunnel. With Cloudflare's cache on, repeated views within `cache.max_age` are answered by
Cloudflare and are not counted. Counts are kept by document id in
`config/state/counters.json`. The wiki's
[API](https://github.com/EduOnieva/pdftunnel/wiki/API) page has examples for Homepage and
Home Assistant.

## Operations

- **Logs.** Both containers log to stdout: one line per request with the visitor's address,
  the host name and the path; cloudflared's own lines; what was reloaded; and what was done
  in the panel. `docker logs pdftunnel`; the compose file rotates them.
- **State.** Everything is under `config/`: `config.yaml`, `routes/` (with the trash inside),
  `site/`, `state/counters.json` and `panel/`. Back that folder up and the containers are
  disposable. A backup can leave out `routes/.incoming/` and `panel/secret.key`.
- **Updating.** `docker compose pull && docker compose up -d`. Image tags follow the
  branches: `latest` is `main`, which moves at releases; `2.5` pins a release and `2` its
  newest; `develop` is the `develop` branch. On Docker Hub (`eduonieva/pdftunnel`) and GHCR
  (`ghcr.io/eduonieva/pdftunnel`), for amd64 and arm64. The release tags are rebuilt every
  Tuesday from the same code, so fixes in the base image arrive with a `pull`, and so does
  the newest cloudflared.
- **CLI.** `docker exec pdftunnel pdftunnel check-config | list | print-config |
  print-page | print-example-config | print-example-pages | healthcheck`, and on
  their own
  `hash-password` and `migrate`. `check-config` and `list` print every address, the
  unlisted ones too.
- **Something wrong.** The wiki's
  [Troubleshooting](https://github.com/EduOnieva/pdftunnel/wiki/Troubleshooting) page goes
  message by message.

## Upgrading from 1.x

From 2.0 to a later 2.x there is nothing to do: a 2.0 `config/` folder works unchanged.

2.0 is a breaking release: a 1.x `config/` folder does not start under it. First pin the
running container to `eduonieva/pdftunnel:1.1`, because `latest` now means 2.0. Then
`pdftunnel migrate` turns the folder into the new layout: it prints its plan first and acts
only with `--no-dry-run`. The wiki's
[Upgrading](https://github.com/EduOnieva/pdftunnel/wiki/Upgrading) page has
the steps and the way back.

## Security

The promise: only switched-on documents are reachable, each under its own host name and
address, and one with a start time not before that moment; the public process cannot change them; no public entry leads to the panel, and it has
one password. Both containers run as an unprivileged user, read-only, with every capability
dropped and `no-new-privileges`. Every served path is resolved and checked to stay inside the
document's own folder; dotfiles and files no document names are invisible. Every answer
carries `X-Content-Type-Options: nosniff`, a referrer policy and a `Cache-Control`; the pages
carry a strict Content-Security-Policy and refuse framing. The status API is off unless a
token enables it, since it names your documents. Security reports go through
[`SECURITY.md`](https://github.com/EduOnieva/pdftunnel/blob/main/SECURITY.md).

What it does not do: the public side has no login of its own. Public documents are public; a
document that is not listed is as private as the people who have its link; anything that must require a login goes behind Cloudflare Access.

## Development

```bash
make install   # uv sync
make check     # lock check, ruff, mypy --strict, tests (coverage gate 85 %)
make build     # docker build -t pdftunnel:dev .
make smoke     # both containers from the image: documents, headers, the panel, a clean stop
```

Work happens on the `develop` branch, which publishes the `develop` image on every push; a
release merges into `main` and tags `vX.Y`. The code layout, the tests, CI and the release
steps are in the wiki's [Development](https://github.com/EduOnieva/pdftunnel/wiki/Development)
page.

## AI assistance

pdftunnel was written with an AI coding assistant (Claude Code). I decided what it does, what
it refuses to do and what is safe, from the route model to the single way in; the assistant
wrote the code, the tests and the documentation to that design, and I read every change
before it lands. Nothing is merged on the assistant's word: the test suite, the image smoke
test and the vulnerability scan run on every push, and the deployment this repository serves
is my own.

## License

[MIT](https://github.com/EduOnieva/pdftunnel/blob/main/LICENSE)
