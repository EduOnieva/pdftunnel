# pdftunnel

Publishes PDFs from a folder through a Cloudflare Tunnel, with a small panel to upload them. Python 3.13, FastAPI + uvicorn, pydantic, jinja2, python-multipart. One Docker image (Alpine) for both commands, public on Docker Hub and GHCR. The repository is **public**.

This file is for an AI coding assistant that works in this repository, and for anyone who wants to know the rules the code is held to. "The owner" is the person who owns the repository.

## How work is done here

- Work **one piece at a time**. At the end of a piece: `make check` passes, `make smoke` passes, the changelog's "Unreleased" section says what changed, then **stop and report, with the changes not committed**. The owner looks at the changes; after his yes they are committed.
- The report says what was built, what the checks showed, and **every choice you made that nobody asked for**.
- If the code and what was asked disagree, or something is not said: **ask**. Do not guess, and do not fill a gap with your own design without saying so.
- Change only what was asked. A problem you see on the way is reported, not fixed on the side.
- When something that was written down turns out to be wrong, say so first; the written rule is corrected, then the code.

## Check the set-up first

At the start of every session look at this before anything else. If all is in place, say so in one line and go on.

- `git status`: you are on `develop` or on a branch made from it, never on `main`. Changes that are already there and are not yours belong to the owner: ask before you touch them.
- `make install` has run: `uv run pytest --version` answers.
- Docker is there for `make build` and `make smoke`. Without it, say so at once: the smoke test is part of every piece of work.
- Files that git ignores stay out of every commit: never `git add -f`. A note of the owner's among them is not edited unless he asks.

## Commands

```bash
make install   # uv sync --frozen
make check     # lock check, ruff format --check, ruff check, mypy --strict, pytest with the coverage gate
make fmt       # ruff format and the auto-fixes
make build     # docker build -t pdftunnel:dev .
make smoke     # scripts/smoke.sh against that image (needs Docker)
```

Run `make check` before you say a piece of work is done. A single test: `uv run pytest tests/unit/test_routes.py -q`.

## Layout

```
src/pdftunnel/
  app.py        the public service: wires the parts; signal handling; stop order
  cli.py        the subcommands
  paths.py      where files live under /config
  store.py      reads routes/: one folder per document, and what is wrong with each
  i18n.py       the texts, English and Spanish
  colors.py     the list page's derived colours and their contrast
  config/       schema.py (pydantic models, path rules), env.py (variables, FILE__), loader.py (parse, watch), pages.py (site/pages.yaml)
  serve/        routes.py (URL -> file, the safety checks), responses.py (headers, 304), counters.py
  access/       jwt.py (Cloudflare Access token)
  tunnel/       supervisor.py (cloudflared as a child process)
  web/          app.py (catch-all route), api.py, health.py, pages.py, middleware.py, templates/, static/
  panel/        guard.py (every request is checked), session.py, password.py, limiter.py, upload.py, files.py (the only writer), address.py, changes.py, pages.py, actions.py, service.py, templates/, static/
  migrate/      from a 1.x folder; v1.py holds the frozen 1.x models
tests/
  unit/         one module per source module; fakes in tests/fakes/
  web/          every public endpoint through httpx against the ASGI app
  panel/        every page and form of the panel, the same way
scripts/smoke.sh  the built image, both containers, as the compose file runs them
scripts/only_patch_updates.py  reads a Dependabot commit for the workflow "Security updates"
docs/wiki/      the guides (pushed to the GitHub wiki by hand)
```

## Rules that shape the code

1. **One place turns a URL into a path on disk:** `RouteTable.match`, with two siblings in the same module for what `site/` serves: the pictures of a list page, and the fonts of the owner's stylesheet. Every safety rule (regular file, resolved path stays inside the document's own folder, no dotfiles, no `..`, checked again on what a link leads to) lives there with its own tests. Never open a file for a request anywhere else. The panel has one such place of its own for the ids in its addresses (`panel/address.py`).
2. **Anything with a side effect takes its dependency as a parameter** (child process, key fetch, time, randomness). Unit tests use fakes and never touch the network.
3. **A broken edit never takes a public page down:** a broken `config.yaml` at startup = refuse with exit code 2 and one line per problem; broken while running = keep the last good state, report once. A broken document or a broken list page is never a refusal: it is reported, and everything else is served.
4. **Secrets** come from the environment or `FILE__<VAR>`. Never in `config.yaml`, never on a command line, never in a log line.
5. **The public process does not write documents.** The panel is the only writer. No tunnel entry may lead to its container; its name may have an entry that leads elsewhere.
6. **The public pages run no JavaScript** and load nothing from another origin.
7. **The public side stands alone.** It must be safe and correct without Cloudflare or a proxy in front, and it never needs a way out to the internet when it runs without its own connector.
8. **Every file pdftunnel writes for itself is written under another name and then renamed.** A reader, a backup or a crash never meets half a file.

### Code that needs extra care

Tell the owner before you change any of these, say what you want to change and why, and bring hostile tests with the change:

- `serve/routes.py`: the matching and its safety checks.
- In the panel: the sign-in, the session cookie, the password hash, the checks on every request (`guard.py`), uploads, file names and paths.

## Style

- `mypy --strict` and the ruff rule set in `pyproject.toml` are the law: every signature typed, `pathlib` (no `os.path`), no `print` outside `cli.py`, no commented-out code, lazy logging arguments, bandit rules on (`S`).
- pydantic models: `ConfigDict(extra="forbid", frozen=True)`.
- Comments say **why**, not what. Module docstrings say what the module is for, in two or three lines. Match the tone of the existing files.
- Line length 100. Run `make fmt` rather than formatting by hand.
- User-facing errors are one clear line with the location (`hosts[1]: must be a host name ...`).
- Every text a person reads in a page is in `i18n.py`, in English and Spanish, with the same keys in both.

## Tests

- `tests/unit` mirrors `src/`; `tests/web` and `tests/panel` go through httpx (`ASGITransport`). `asyncio_mode = "auto"`.
- `filterwarnings = ["error"]`: a deprecation warning fails the test. Fix the cause, do not silence it.
- Coverage gate 85 %, real coverage above 99 %. New code comes with its tests in the same piece of work.
- Security rules get hostile tests: traversal, symlinks both ways, NUL bytes, odd file names, wrong host, forged requests.
- A test compares against pdftunnel's own words, never against the words of a Python or library error: those change between versions.
- Test data uses `example.com` names and the tiny PDF in `tests/conftest.py`.
- **A change to a page or a form of the panel is tried in a real browser before it is called done**, not only with curl or the test client. A browser sends headers that those do not (`Origin`, for one), and a panel that passed every test was once unusable from a browser.
- A measurement says where it was made. Memory numbers are taken with the folders on a disk: on a memory file system the files themselves count.

## Dependencies and the image

- Every dependency is pinned to an exact version in `pyproject.toml`; `uv.lock` is committed; `make lock-check` must pass.
- **No new dependency without asking.** The image builds with `UV_NO_BUILD=1`: a package without a musl wheel fails the build.
- The image runs as an unprivileged user, read-only, all capabilities dropped. Do not add anything that needs more.
- GitHub Actions are pinned to commit SHAs; leave them to Dependabot. Every published image is built without the layer cache.

## Git

- Branches: `wip` (for trying things out, CI only) -> `develop` (where work happens; publishes the `develop` image on every push) -> `main` (publishes `latest`). A tag `vX.Y` publishes `X.Y` and `X`.
- **Never commit before the owner has seen the changes and said so. Never push, merge into `develop` or `main`, tag, or run the Release workflow unless he asks in clear words.** People run `latest`.
- Commit messages are semantic (`feat:`, `fix:`, `docs:`, `test:`, `refactor:`, `build:`, `ci:`, `chore:`): a short title and one paragraph that explains why. A commit may carry the assistant's `Co-Authored-By` line; it carries no link to a session.
- Versions have two parts (`1.1`, `2.0`). A release sets `version` in `pyproject.toml` and turns the changelog's "Unreleased" section into the version with its date.

## Privacy

- This repository is public. Use `docs.example.com`, `files.example.com` and the like in code, tests, examples, docs and commit messages. Never a real host name, token, address or e-mail, and never the name of a real server or deployment.
- `pdftunnel check-config` and `list` print every address, the unlisted ones too. Never ask for their output from a real deployment, and never paste such output into a file.
- Stay inside this repository. Do not open, list or search anything outside it unless you are asked to.
- No logo of another company goes into this repository: not in code, not in tests, not in the docs, not in a screenshot. The icons of a list page are files that the owner of a site puts into `site/`. Tests and screenshots use made-up names and pictures.

## Working with the owner

- Plain, simple English. Short steps.
- A question gets an answer, not a change.
- Check current documentation before you rely on what you remember about a library, about Docker or about Cloudflare; say when a fact was read and where.
- Say plainly what was tried and what was not. "Tried with curl" is not "tried in a browser".
- When he asks for something you think is a bad idea, say why once, then ask again before you do it.
- Do not add steps, options or files that the finished product does not need.
- A command that changes something on disk does nothing by default and prints its plan. The flag that makes it act is `--no-dry-run`. Do not offer another name for it.
