# Operations

## Replacing a file

**In the panel:** open the document, choose the new file. The old one goes to the trash and
the address never answers "not found" in between. The panel replaces a file that is stored
under a PDF's name; another kind of file, in a document made by hand, is replaced by hand.

**By hand:** do not copy the new version over the old one. A tool that writes in place (`cp`,
git) leaves a moment in which the file is cut short, and an answer from that moment can be
kept by a cache for `cache.max_age` seconds. Copy the new file under another name into the
same folder, then rename it:

```bash
cp new.pdf config/routes/price-list-k3f9/new.tmp
mv config/routes/price-list-k3f9/new.tmp config/routes/price-list-k3f9/price-list.pdf
```

The rename is one step: a visitor gets the whole old file or the whole new one. The other
name is harmless meanwhile, because only the file that `route.yaml` names is served.

Either way the next request serves the new file, with a new `ETag`. With the Cache Rule of
[[Cloudflare]] on, Cloudflare may show the old file for up to `cache.max_age` seconds; purge
the URL there to be immediate.

A file copied as root may not be readable by the containers' user; the address is "not
found" until `chmod a+r`. `check-config`, `list` and `/api/status` say which documents have no
file.

## Logs

One line per request at `INFO`: the visitor's address, the method, the host name and the
path, the status, the bytes sent, the time. Health checks are logged at `DEBUG` only.
cloudflared's lines are relayed under the `cloudflared` logger; the two that matter are
`Registered tunnel connection` and the error that precedes an exit.

```
2026-12-06 18:48:37 INFO    pdftunnel.config.pages: List pages: 1 working, 0 broken
2026-12-06 18:48:37 INFO    pdftunnel.app: pdftunnel 2.0 with cloudflared 2026.10.7, 1 host name(s), documents: 3 served, 0 off, 1 broken; on 127.0.0.1:8080, config /config/config.yaml
2026-12-06 18:48:38 INFO    cloudflared: Tunnel connected
2026-12-06 18:48:55 INFO    pdftunnel.access: 203.0.113.9 GET docs.example.com/price-list 200 48211B 3ms
2026-12-06 18:49:14 INFO    pdftunnel.app: Documents reloaded: 4 served, 0 off, 1 broken
```

What to search for:

| Text | Meaning |
|---|---|
| `routes/<id> is broken: ...` | That document is "not found" until it is repaired. Said once, and again when the problem changes |
| `routes/<name> is not a document` | A folder whose name is not an id: it must look like `price-list-k3f9` |
| `pages.yaml` | Every problem with a list page starts with the file's name |
| `config.yaml not reloaded` | A broken edit; the last good configuration is in use |
| `Documents reloaded` | What is served after a change in `routes/`. A file that was only touched, or an edit that changes no setting (a comment), is read again and says nothing |

The panel's container logs its requests the same way, and every action as one JSON line
([[The panel]]). The compose file rotates both logs at three files of 10 MB.

## Counters

Each document counts its **opens**: requests for the whole file that reached pdftunnel. With
Cloudflare's cache on, repeated views within `cache.max_age` are answered by Cloudflare and
are not counted.

In detail: one open is one `GET` without a `Range` header. A browser's PDF viewer then fetches
pieces, which are not counted again, and `HEAD` requests are not counted. A revalidation that
is answered `304` **is** counted: the visitor asked for the file and already had it. A view of
a list page or of a folder listing is not counted anywhere.

The counts are kept by document id, so they survive a change of address. They live in memory
and are written to `config/state/counters.json` once a minute and at shutdown; `/api/status`,
`pdftunnel list` and the panel show them. Counts of documents that are gone are kept: a
document can come back from the trash. To reset, stop the public container and delete the
file.

## Memory

Measured on the 2.0 image on one machine; take the numbers as a size, not as a promise.

| | Public container | Panel |
|---|---|---|
| At rest | about 43 MiB | about 43 MiB |
| Highest at start | about 85 MiB | about 85 MiB |
| A sign-in | | about 110 MiB, for a moment |
| An upload of 100 MB | | about 46 MiB of its own, with a short rise to 86; the upload itself is never held in memory |
| 200 downloads of a 10 MB file at once, with 500 list pages | 120 MiB, no request failed | |

The compose file limits the public container to 512 MiB and the panel to 256 MiB. Docker also
counts the file cache against a container, so `docker stats` shows more after a large upload:
about 165 MiB after one of 100 MB, and the limit itself after a few. That part is given back
when memory is needed: six uploads of 100 MB in a row under the 256 MiB limit all finished,
and a sign-in after them worked.

**`routes/` belongs on a disk.** On a memory file system (tmpfs) the uploaded files are
themselves memory: they are counted against the panel's limit and cannot be given back, and
without swap the third upload of 100 MB gets the container killed. `/tmp` is the only memory
file system the compose file gives the containers, and nothing of an upload is written there.

## The tunnel

cloudflared runs as a child of the public container. Its version is in the start line of the
log and in `/api/status`; a rebuilt image carries the newest one ([[Installation]]). If it
exits (a revoked token, a network change it did not recover from), the application logs the
exit code, waits 1, 2, 5, 10 and then 30 seconds between attempts, and starts it again;
`/healthz` says 503 meanwhile. `docker stop` sends SIGTERM: the web server stops accepting,
cloudflared gets SIGTERM and ten seconds, the counters are written, and the container exits 0.

With `TUNNEL_MODE=external` there is no cloudflared here ([[Behind a reverse proxy]]).

## Two machines

Two public containers with the same tunnel token are two replicas of one tunnel. Cloudflare
sends each request to one of them and does not balance between them by a rule you choose.

- Both need the same `routes/`, `site/` and `config.yaml`.
- Each keeps its own counters.
- With the panel there must be **one writer**: one panel, writing one `routes/` folder that
  both public containers read.

**Moving to another machine without a cut:** copy `config/` to the new machine, start the
public container there with the same token, wait until the tunnel's page at Cloudflare shows
both connectors, then stop the old one.

## The CLI

```
docker exec pdftunnel pdftunnel check-config            # validate everything, list documents and pages
docker exec pdftunnel pdftunnel list                    # the documents as a table, with their opens
docker exec pdftunnel pdftunnel print-config            # the general settings in use, as YAML
docker exec pdftunnel pdftunnel healthcheck             # what Docker's HEALTHCHECK runs
docker exec pdftunnel pdftunnel print-page --host <name> > page.html   # a list page as one file
docker run --rm eduonieva/pdftunnel print-example-config   # the commented config.yaml
docker run --rm eduonieva/pdftunnel print-example-pages    # the commented site/pages.yaml
docker run --rm eduonieva/pdftunnel token [--length N]     # random characters for a secret address
docker run --rm -it eduonieva/pdftunnel hash-password      # the line for the panel's password
docker run --rm -v "$PWD/config:/config" eduonieva/pdftunnel migrate --host <name>   # from 1.x
```

**Careful:** `check-config` and `list` print every address, the secret ones too. Do not paste
their output where others read it.

`print-page` shows a list page before its host name is public ([[The list page]]). It prints
only the cards that the page has, so a document's address is in its output only when that
document is on the page.

`check-config` also says, one line each, what the public container and what the panel would
refuse to start with. Its exit code is 2 only for a broken `config.yaml`; broken documents and
broken list pages are listed, and the exit code is 0. A list page that is broken still gets
its other lines (a named picture that is missing, a colour pair that reads badly), from what
can be read of its block: one run shows everything. A command that changes something on disk
(`migrate`) only prints its plan unless `--no-dry-run` is given.

## Backing up

`config/` is the whole state: `config.yaml`, `routes/` (the trash is inside it), `site/`,
`state/`, `panel/` and `custom.css`. A backup can leave out two things: `routes/.incoming/`
(unfinished uploads) and `panel/secret.key` (the panel makes a new one when it is missing;
every session then ends). New containers with the same folder and token continue where the
old ones were, counters included.

Every file that pdftunnel writes for itself is written under another name and then renamed,
so a backup never meets half a file. The one exception is `panel/actions.log`, which grows at
its end.
