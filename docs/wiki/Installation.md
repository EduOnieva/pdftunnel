# Installation

## The compose file

[`docker-compose.yaml`](https://github.com/EduOnieva/pdftunnel/blob/main/docker-compose.yaml)
in the repository is the reference. It runs two containers from the same image:

| Container | Command | What it does |
|---|---|---|
| `pdftunnel` | `run` (the default) | The public side: serves the documents through the tunnel. It only reads them |
| `pdftunnel-panel` | `admin` | The panel: upload and manage documents with one password. The only writer |

Both run read-only as the same unprivileged user, with every capability dropped. The public
one publishes no port. The panel's port is mapped to `127.0.0.1` only; [[The panel]] says what
to put in front of it.

## Before the first start

Docker makes a missing host path of a mount as a folder, and that folder belongs to root. A
missing `config.yaml` would become a folder, and a folder made that way cannot be written by
the containers' user. So make everything yourself first, as the user the containers run as:

```bash
mkdir -p pdftunnel/config/{routes,site,state,panel} && cd pdftunnel
curl -fsSLO https://raw.githubusercontent.com/EduOnieva/pdftunnel/main/docker-compose.yaml
docker run --rm eduonieva/pdftunnel print-example-config > config/config.yaml
printf 'TUNNEL_TOKEN=%s\n' 'eyJ...' > .env
docker run --rm -it eduonieva/pdftunnel hash-password     # save its one line as ./panel_password_hash
```

Then write your host names into `config/config.yaml` (`hosts:` and `panel.host`,
[[Configuration]]) and `docker compose up -d`.

The password must have 12 characters or more. The command asks for it twice at a silent
prompt. To write the file in one step instead (bash):

```bash
read -rsp 'Password: ' p && printf '%s\n' "$p" \
  | docker run --rm -i eduonieva/pdftunnel hash-password > panel_password_hash; unset p
```

`pdftunnel check-config` says, one line each, what either container would refuse to start
with: no token, no `panel.host`, no password hash, a folder that cannot be written.

## The folders and their owner

The image runs as uid 1000, gid 1000. Who needs what:

| Folder | `pdftunnel` (public) | `pdftunnel-panel` |
|---|---|---|
| `config.yaml` | reads | reads |
| `custom.css`, or `site/custom.css` | reads | does not touch |
| `site/` | reads | reads `pages.yaml` only |
| `routes/`, with `.incoming/` and `.trash/` inside | reads, and never serves the two dot folders | reads and writes |
| `state/` | reads and writes | reads (to show the opens) |
| `panel/` | no mount at all | reads and writes |

The mounts in the compose file enforce this: the public container gets `routes/` read-only and
no `panel/`. Three ways to make the owner right:

- Create the folders as a user whose uid is 1000, which is the first user on most Linux
  installs. Then nothing else is needed.
- Add `user: "<uid>:<gid>"` to **both** services with the ids of the user who owns the folders
  (`id -u`, `id -g`). Any ids work; the image has no files the user must own.
- `chown -R 1000:1000 config`.

The panel refuses to start when it cannot write `routes/` or `panel/`, and names the user id
in its line: `routes/ is not writable by user 1000`. The public container does not refuse for
`state/`: it warns at its start (`cannot create /config/state: ...`), keeps the counters in
memory and serves. A forgotten mount shows the same way, since the root is read-only.

The panel sets the modes of what it writes: files 0644, folders 0755. A file you copy in by
hand must be readable by that user as well; one copied as root with mode 600 is "not found"
until `chmod a+r`.

## Single-file mounts

`config.yaml` is mounted as one file. An editor, `git` or a deploy tool that **replaces** the
file (writes a new one, then renames it) leaves the containers with the old one: they keep
showing it until they are restarted, and even a later edit of the new file is not seen. Only
an edit in place of the very file the container started with arrives without a restart. Two
ways out: restart both containers after such a replacement, or mount a folder that holds the
file. `site/` is mounted as a folder for this reason, so a new `pages.yaml` is always seen.

## The secrets

`TUNNEL_TOKEN` in `environment:` is the simple way, and `.env` keeps it out of the compose
file. It is still visible to anyone who can run `docker inspect`. To keep it in a file, as the
compose file already does for the panel's password hash:

```yaml
services:
  pdftunnel:
    environment:
      - FILE__TUNNEL_TOKEN=/run/secrets/tunnel_token
    secrets:
      - tunnel_token
secrets:
  tunnel_token:
    file: ./tunnel_token
```

Compose hands such a file in as it is on the host, with its owner and its mode; `uid`, `gid`
and `mode` in the compose file are ignored for a secret that comes from a file. So the user of
the containers must be able to read it on the host (`chmod a+r`, or make it as that user). A
line end at the end of the file is fine.

Inside the container the token reaches cloudflared through its own environment variable,
never as a command-line argument, so `ps` on the host does not show it.

## The hardening, and what it costs

| Setting | Why | What it prevents you from doing |
|---|---|---|
| `read_only: true` | nothing in the image needs writing; the mounts and a tmpfs at `/tmp` are all it writes | nothing |
| `cap_drop: [ALL]` | an unprivileged user with no capabilities | nothing; the server binds a high port |
| `no-new-privileges` | no setuid binary is needed | nothing |
| `routes/` read-only in the public container | what serves the internet cannot change a document | nothing |
| no `ports:` on the public container | only cloudflared, inside the container, reaches the server | reaching it from the LAN; see below |
| the panel's port on `127.0.0.1` | only a proxy on the same machine reaches the panel | opening the panel from another machine without that proxy |
| `mem_limit` | 512 MiB for the public container, 256 MiB for the panel | nothing in normal use; see *Memory* in [[Operations]] |
| user 1000 | a compromise of the server is not root in the container | mounting files the user cannot read |

The image has no `VOLUME` line. With mounts on sub-folders only, Docker would otherwise add an
unnamed volume at `/config`, and a forgotten mount would be written there without a word.

## Without the panel, in one container

The panel is optional. One container with the whole folder works as in 1.x, with documents
made by hand ([[Configuration]]):

```yaml
services:
  pdftunnel:
    image: eduonieva/pdftunnel:latest
    restart: unless-stopped
    security_opt: [no-new-privileges:true]
    cap_drop: [ALL]
    read_only: true
    tmpfs: [/tmp]
    volumes:
      - ./config:/config
    environment:
      - TUNNEL_TOKEN=${TUNNEL_TOKEN}
```

Here the first start writes a commented `config/config.yaml` when the folder is writable.

## Local testing without a tunnel

The public server listens on `127.0.0.1` inside the container, so mapping a port does nothing
until `WEB_BIND=0.0.0.0` is also set. `localhost` is a valid entry of `hosts:` for this:

```bash
docker run --rm -v "$PWD/config:/config" -e TUNNEL_TOKEN=bogus -e WEB_BIND=0.0.0.0 \
  -p 127.0.0.1:8080:8080 eduonieva/pdftunnel
```

A bogus token makes cloudflared exit and restart every few seconds; the documents are served
regardless, `/healthz` says 503. `TUNNEL_MODE=external` starts no cloudflared at all
([[Behind a reverse proxy]]). Do not leave a published port in production without knowing what
stands in front: a request that arrives that way did not pass through Cloudflare.

For the panel on your own machine, `panel.host: localhost:8081` works with the compose file's
port: browsers keep the sign-in cookie on `http://localhost` (tried with Chrome).

To try both sides together, the public side needs another name than the panel: `panel.host`
must not be one of `hosts:`, and the two are compared without the port, so `localhost` and
`localhost:8081` clash (`panel.host: must not be one of hosts:`). Give the public side
`docs.localhost` in `hosts:` and open it at `http://docs.localhost:8080/`: a browser takes
every name that ends in `.localhost` as the machine itself (tried with Chrome). The links the
panel shows start with `https://` and have no port; on a local try, open the same address
with `http://` and the port.

## Image tags and updating

| Tag | Tracks |
|---|---|
| `latest` | the `main` branch, which moves at releases |
| `2.6`, `2` | a release, and the newest release of that major |
| `develop` | the `develop` branch, where changes land first |

`docker compose pull && docker compose up -d` updates. The release tags are rebuilt every
Tuesday (04:23 UTC) from the same code, so fixes in the Python base image and the Alpine
packages arrive without a new version, and so does cloudflared: every build copies the newest
release from Cloudflare's own image. To pick a release up before Tuesday, open the
repository's *Actions* tab, choose *Release*, *Run workflow* on `main`, wait a few minutes and
`pull`. The first line of the log and `/api/status` name the cloudflared version in use.
Images are published for amd64 and arm64, on Docker Hub (`eduonieva/pdftunnel`) and GHCR
(`ghcr.io/eduonieva/pdftunnel`), with provenance and an SBOM.

An older release tag (`2.5`, `2.4`, `2.3`, `2.2`, `2.1`, `2.0`, `1.1`) is no longer rebuilt once a newer release is out: the
rebuild follows `main`. A container that stays on such a tag keeps the cloudflared and the
Alpine packages of its last build ([[Upgrading]]).

## Portainer

Paste the compose file as a stack, set `TUNNEL_TOKEN` in the stack's environment variables,
and change the `./config/...` paths and the secret's file to absolute paths on the host, since
relative paths resolve against Portainer's own data directory. The owner rules above apply.
