# Development

Python 3.13, FastAPI with uvicorn, pydantic for the configuration, PyJWT for the Access
token, jinja2 for the pages, python-multipart for the panel's uploads. The package is
`pdftunnel` under `src/`, installed into a virtualenv with [uv](https://docs.astral.sh/uv/).

```bash
make install   # uv sync --frozen
make check     # lock check, ruff format and lint, mypy --strict, tests, coverage gate 85 %
make fmt       # ruff format and the auto-fixes
make build     # docker build -t pdftunnel:dev .
make smoke     # scripts/smoke.sh against that image
```

## Layout

```
src/pdftunnel/
  app.py          the public service: wires the parts, owns the signal handling and the stop order
  cli.py          the subcommands
  paths.py        where files live under /config
  store.py        reads routes/: one folder per document, and what is wrong with each
  i18n.py         the texts, in English and Spanish
  colors.py       the list page's derived colours and their contrast
  config/         schema.py (pydantic models, the path rules), env.py (variables, FILE__),
                  loader.py (parse, validate, the example text, the watcher), pages.py
                  (site/pages.yaml)
  serve/          routes.py (URL to file, the safety checks), responses.py (headers, 304),
                  counters.py (opens per document, persisted)
  access/         jwt.py (the Cloudflare Access token: key cache, verification)
  tunnel/         supervisor.py (cloudflared as a child process: start, relay, restart, stop)
  web/            app.py (the catch-all route), api.py, health.py, pages.py, middleware.py
                  (security headers, the visitor's address, access log), templates/, static/
  panel/          the panel: guard.py (every request is checked), session.py, password.py,
                  limiter.py, upload.py (the streamed upload), files.py (the only writer),
                  address.py, changes.py, pages.py, actions.py, service.py, templates/, static/
  migrate/        from a 1.x folder; v1.py holds the frozen 1.x models
tests/
  unit/           one module per source module; a fake cloudflared in tests/fakes/bin and a
                  fake Access key pair in tests/fakes/access.py
  web/            every public endpoint through httpx against the ASGI app
  panel/          every page and form of the panel, the same way
scripts/smoke.sh  the built image, as the compose file runs it, with a bogus token
scripts/only_patch_updates.py  reads a Dependabot commit for the workflow "Security updates"
docs/wiki/        these pages; pushed to the GitHub wiki
```

A few rules shape it.

- **One place turns a URL into a path on disk:** `RouteTable.match`, with two siblings in
  the same module for what `site/` serves: the pictures of a list page, and the fonts of the
  owner's stylesheet. The safety rules (inside the document's own
  folder, no dotfiles, regular files only, links resolved and checked again) live there with
  their own tests. The panel has one such place of its own for the ids in its addresses.
- **Anything with a side effect takes its dependency as a parameter** (the child process, the
  key fetch, time, randomness), so the unit tests run in seconds with fakes and the smoke test
  is the only place a real image runs.
- **A broken edit never takes a public page down.** A broken `config.yaml` at startup is a
  refusal; while running, the last good state stays. A broken document or list page is never a
  refusal.
- **The public process does not write documents.** The panel is the only writer.
- **The public pages run no JavaScript** and load nothing from another origin.

## Tests

- **Unit** (`tests/unit`): the schema's rules, the loader and the watcher, the store, matching
  against a folder with traversal attempts and links in both directions, the counters, the
  Access verifier with tokens signed by a generated key, the supervisor against the fake
  binary, the list pages' settings and colours, `migrate`, the CLI, the panel's password,
  session, sign-in limit, upload reader and writer, a document's start time with a clock the
  tests set (also through the two nights of a year on which the clocks change), and both
  applications started on a free port, reloaded, and stopped with a real SIGTERM. Those two
  also send a forwarded address through the real server with `TRUSTED_PROXIES` set.
- **Web** (`tests/web`): files with every header, Range, conditional requests, folder
  documents, host names, what must be "not found", Access documents with and without a token,
  the counters, the list page and its escaping, the status API, the health check.
- **Panel** (`tests/panel`): the checks on every request, the sign-in, every form, uploads
  that are too big, cut short or not a PDF, hostile names, ids and addresses, the trash, and
  a start time from the form's fields to `route.yaml` and back to the page.
- **Smoke** (`make smoke`): the image under the compose file's constraints with a bogus
  token: the public container, a run without its own connector, a run in a named time zone,
  and the panel next to the public container with the split mounts: an upload, the visitor's
  address behind a trusted proxy, a document that opens by itself at its time with nothing
  written, and a timed upload under a zone name of old that only the image's own time zone
  data knows.
- **A real browser**, by hand, for every change to a page of the panel: a browser sends what
  the tests do not (`Origin`), and only a browser has a time zone of its own.

`filterwarnings = error`, so a deprecation fails the test that triggers it. Coverage is
above 99 %; the gate is 85 %.

## CI and the images

Every push to `main`, `develop` and `wip` runs the quality job on Python 3.13 and 3.14 (the
latter informational), an amd64 image build with the smoke test, and an arm64 build. The
Release workflow publishes images on pushes to `main` and `develop` and on tags:

| Event | Tags published |
|---|---|
| push to `develop` | `develop` |
| push to `main` | `latest` |
| tag `vX.Y` | `X.Y` and `X` |
| every Tuesday at 04:23 UTC, and on demand | `latest`, `X.Y` and `X` rebuilt from `main` |
| a patch security update merged by itself (below) | `latest`, `X.Y` and `X` rebuilt from `main` |

Every published image is built without the layer cache, so it has the Alpine packages of
that day. Images go to Docker Hub and GHCR for amd64 and arm64, with provenance and an SBOM. The
runtime image is Alpine, upgraded at build time, with tini and tzdata, the locked virtualenv,
and cloudflared copied from `cloudflare/cloudflared:latest`, so every build carries the newest
cloudflared; the Dockerfile pins everything else. pip and the other interpreter tooling are
removed. To scan a build without mounting the
Docker socket:

```bash
docker save pdftunnel:dev -o /tmp/pdftunnel.tar
docker run --rm -v /tmp:/scan:ro aquasec/trivy image --input /scan/pdftunnel.tar
```

Actions are pinned to commit SHAs; Dependabot keeps them, the Python lock file and the base
images current, grouped, with a 14-day cooldown after a release; a major update comes by
itself, and a security fix follows its own path (below).

### Scanner findings in cloudflared

Scanners read the Go module list inside the cloudflared binary. Two things follow. Advisories
against `golang.org/x/...` modules are real pending updates that only Cloudflare can ship by
building a new release, which the next image build picks up. And CVE-2020-24356, a Windows-only
issue fixed in 2020.8.1, is matched on every build because Cloudflare embeds a `v0.0.0`
pseudo-version in the binary. `.vex/cloudflared.vex.json` is the OpenVEX statement that
declares it not applicable; the Dockerfile copies it into the image for local scans, and the
Release workflow rewrites its product list with the tags and digest just pushed and attaches
it as an attestation, which is where Docker Scout looks once an image carries SBOM and
provenance attestations. A new finding of the same kind gets a new statement in that file,
with its justification written out.

## Updates of what pdftunnel depends on

Three things keep the published images current, each in its own way:

| What | How it arrives |
|---|---|
| The Alpine packages and cloudflared | By themselves, at every build: so every Tuesday at the latest |
| A newer version of a Python package, an Action or a base image | Dependabot opens a pull request against `develop`, weekly, 14 days after the version came out. Minor and patch updates come together, a major one by itself. A person merges it; it is in `latest` at the next release |
| A **security fix** for a Python package | Dependabot opens a pull request against `main` at once, without the 14 days. A **patch** update (1.2.3 to 1.2.4) merges by itself when CI is green; anything bigger waits for a person |

The third row is the workflow *Security updates*. It merges a pull request only when CI
succeeded on it, Dependabot opened it against `main`, it has one commit of Dependabot's that
changes nothing but `pyproject.toml` and `uv.lock`, and every update in it is a patch
(`scripts/only_patch_updates.py` reads that from the commit message, and says no to whatever
is unclear). Then it starts the Release workflow on `main`, which publishes `latest`, `X.Y` and
`X`, and merges `main` into `develop`. When that last merge does not go through by itself, the
run says so, and it is done by hand.

- It needs two settings of the repository: *Dependabot alerts* and *Dependabot security
  updates*. Without them no such pull request is ever opened, and the workflow does nothing.
- A fix that comes as a minor or a major update is not merged: its pull request stays open,
  with CI's result on it. Packages numbered `0.x` release their fixes that way.
- Dependabot's list says of most packages what kind of update it is, and that line decides.
  Of some it does not say; a package that another package pulls in is the usual case. Then
  the two versions in the text of the message decide: both must be three plain numbers, the
  first two the same and the last one bigger (`0.16.0` to `0.16.1`), and the new one must be
  the version the list names. A version written any other way (`1.2.3.post1`, `2026.12`)
  waits for a person.
- After such a merge `main` has a commit that no release names. The image still says the
  version of the last release, as it does after a Tuesday rebuild.

## Branches and releases

Work happens on `develop`. `wip` is the scratch branch for trying things out. A release:

1. Set `version` in `pyproject.toml` (two parts: after 2.5 comes 2.6) and turn the
   changelog's *Unreleased* section into the version with the date.
2. Commit on `develop`, merge `develop` into `main`, tag `vX.Y`, push both branches and the
   tag. The Release workflow refuses a tag that does not match the package version.
3. Create the GitHub release from the tag with the changelog section as its notes.

Commit messages are semantic (`fix:`, `feat:`, `docs:`, `ci:`, `build:`, `refactor:`,
`style:`, `chore:`) with a short title and one explanatory paragraph.

## The wiki

These pages live in `docs/wiki/` in the repository, so they are versioned with the code and
reviewed like it. Publishing them:

```bash
git clone git@github.com:EduOnieva/pdftunnel.wiki.git /tmp/wiki
cp docs/wiki/*.md /tmp/wiki/ && cd /tmp/wiki && git add -A && git commit -m "Sync from docs/wiki" && git push
```

## Contributing

Issues are disabled on the repository. A pull request against `develop` with a passing
`make check` is welcome; a security problem goes through the private channel in
[SECURITY.md](https://github.com/EduOnieva/pdftunnel/blob/main/SECURITY.md).
