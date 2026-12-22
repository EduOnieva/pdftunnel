# Upgrading

**From 2.0 to a later 2.x there is nothing to do.** A 2.0 `config/` folder works unchanged:
pull the image and start it. Everything new is optional (the
[changelog](https://github.com/EduOnieva/pdftunnel/blob/main/CHANGELOG.md) has the list). One
thing the other way round: a `pages.yaml` that uses a key of 2.1 (`logo_dark`, `icon_dark`)
breaks that host name's page under a 2.0 image, so pull first, then add the keys. The same
holds for a document with a start time (`starts_on`, 2.3): an older image does not know the
key and reports that one document as broken, so it is not served there, before its time or
after. Before going back to an older image, switch such a document on or off in the panel,
which takes the key out, or take it out by hand.

The rest of this page is the step from 1.x.

## From 1.x

2.0 is a breaking release. A 1.x `config/` folder does not start under 2.0: `config.yaml` is
refused with lines that say where each key moved. `pdftunnel migrate` turns the folder into
the new layout, and everything it replaces is kept for the way back.

## First: pin 1.x

`latest` follows the `main` branch, and from the release on that is 2.0. A `docker compose
pull` would put 2.0 on top of a 1.x folder. So, before anything else, in the compose file of
the running container:

```yaml
    image: eduonieva/pdftunnel:1.1
```

Said plainly: once 2.0 is released, the tag `1.1` is no longer rebuilt on Tuesdays, because
the rebuild follows `main`. A container that stays on `1.1` keeps the cloudflared and the
Alpine packages of its last build. Pinning is a place to stand while you upgrade, not a place
to stay.

## What changes

| 1.x | 2.0 |
|---|---|
| `routes:` in `config.yaml` | one folder per document: `routes/<id>/route.yaml` and its file |
| files under `config/files/` | each file inside its document's folder |
| no host names: every name saw the same routes | `hosts:` in `config.yaml`; each document belongs to one |
| `site.index`, `site.title` | a list page per host name, in `site/pages.yaml` |
| `listed: true` by default: "on the index page" | `listed: false` by default; `true` also means "open to search engines" |
| edits within 2 seconds | documents within 2 seconds; `config.yaml` and `pages.yaml` in 2 to 4 |
| a route's counter, by its path | a document's counter, by its id |
| `/api/status` lists `routes` | it lists `documents` ([[API]]) |
| sub-folders of a folder route: served, on no page | with `listing: true` each has a page of its own, and a row in the listing above it |
| behind a link made by hand, the reader saved the name of the file it leads to | the reader saves the name that was asked |

## The steps

1. **Look at the plan.** It changes nothing:

   ```bash
   docker run --rm -v "$PWD/config:/config" eduonieva/pdftunnel:2.0 \
     migrate --host docs.example.com
   ```

   `--host` is the host name every route moves to; 1.x had none, so it is required.
   `--route /catalogue/=catalogue.example.org` gives one route another name, and can be given
   several times. The plan shows, for each route, its new id, folder, host name and address;
   what happens to `config.yaml` and to the counters; and every problem it sees. The ids of
   the plan are the ids of the real run. If the folder belongs to another user than 1000, add
   `--user "$(id -u):$(id -g)"` to `docker run`.

2. **Stop the 1.x container.** While it runs it writes its counters again, every minute and
   when it stops. `migrate` cannot see a running container.

3. **Run it for real:** the same command with `--no-dry-run` at the end.

   - Each route becomes `routes/<id>/` with a **copy** of its file. `files/` is left as it is.
   - Only what 1.x would serve is copied: no dotfile, and no link that leaves `files/`.
   - `config.yaml` is kept as `config.v1.yaml`, and `state/counters.json` as
     `state/counters.v1.json`. The new `config.yaml` has `hosts:` and your `cache` and
     `access` values. The counts are carried over to the new ids.
   - With `site.index: true`, `site/pages.yaml` is written with one block for the `--host`
     name, so the index page lives on as that name's list page.
   - It refuses to run twice, and it never writes over a backup. If it fails half-way it says
     so in plain words; `config.yaml` is replaced last, so 1.x still works until then.

4. **Read the plan's warnings.** Two matter most:

   - `listed: true` is written out for every route that had it, and in 1.x that was the
     default. In 2.0 those documents, the ones with an address nobody was meant to guess among
     them, are on the list page from the
     day their host name has one, and they are open to search engines. Set `listed: false` in
     the `route.yaml` of each one that must stay private.
   - A `custom.css` was written for the 1.x pages. It now also lands on the list pages.

5. **Start 2.0.** Either keep one container with `./config:/config` and change the image tag,
   or take the two-container compose file with the panel ([[Installation]]).

6. **At Cloudflare:** each tunnel entry needs an empty path now, and one entry per host name
   is enough ([[Cloudflare]]).

7. **Check, then tidy.** `docker exec pdftunnel pdftunnel check-config` lists every document
   (it prints every address, the unlisted ones too). Open a few links. Once all is well, `config/files/`
   can be deleted. A dashboard that reads `/api/status` needs the new field names.

## The way back

1. Stop the 2.0 container.
2. Rename `config/config.v1.yaml` to `config/config.yaml`, and
   `config/state/counters.v1.json` to `config/state/counters.json`.
3. Start the image `1.1` again.

`files/` was never touched. `routes/` and `site/` may stay: 1.x does not look at them.
Documents that were uploaded in the panel meanwhile exist only under `routes/`.
