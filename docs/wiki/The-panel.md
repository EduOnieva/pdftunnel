# The panel

A small web page to publish documents without touching a file: upload a PDF, choose its
settings, get the link. It is the same image started with `command: ["admin"]`, as a second
container. It is the only thing that writes documents; the public container only reads them.

There is one password and there are no users.

## Where it must and must not be reachable

**No tunnel entry may lead to the panel's container.** The panel is not made to face the
internet: it has one password and nothing else.

- It speaks plain HTTP on its port. **HTTPS must stand in front of it**: a reverse proxy on a
  private network, for example on a VPN address. The sign-in cookie is `Secure`, so a browser
  only sends it back over HTTPS. Over plain `http://`, on any name but `localhost`, the
  sign-in never holds: the right password leads back to the sign-in page.
- It answers only under `panel.host`. The `Host` header is compared whole, the port included,
  so the proxy must hand it on unchanged. Under any other name every address is "Not found".
- The panel's name may have a tunnel entry that leads **elsewhere**, for example to a page
  that refuses. Never to this container.
- Behind a proxy, set `TRUSTED_PROXIES` on the panel to the proxy's address. Without it every
  visitor has the proxy's address, and five wrong passwords by anyone lock everyone out for 15
  minutes. See [[Behind a reverse proxy]].
- A limit that the proxy puts on the size of a request must be above `panel.upload_max_mb`.

For a first try on your own machine, `panel.host: localhost:8081` and the compose file's port
are enough: browsers treat `http://localhost` as secure (tried with Chrome).

## The password

```bash
docker run --rm -it eduonieva/pdftunnel hash-password
```

It asks twice at a silent prompt, refuses fewer than 12 characters, and prints one line:

```
scrypt:n=65536,r=8,p=1:<salt>:<hash>
```

That line is not the password, and the password cannot be read from it. It is one word on
purpose: no white space, and no `$`, `+` or `/`, so it survives a shell, a `.env` file and a
compose file. Carry it as a file: save the line as `panel_password_hash`, readable by the
containers' user, and the compose file hands it in as a secret through
`FILE__PANEL_PASSWORD_HASH`. A line end at the end of the file is fine. Through a pipe the
command reads one line and asks nothing ([[Installation]] has the full command).

- **To change the password:** make a new line, replace the file, restart the panel. Every
  session ends.
- **Wrong passwords:** after 5 from one address within 15 minutes, that address must wait
  until the 15 minutes have passed. Every wrong password is written to the log.
- **Memory:** checking a password takes about 64 MiB more than rest, for a moment. One check
  runs at a time; at most 10 wait, and one more is asked to try again in a moment.

## The session

A correct password sets one cookie (`__Host-pdftunnel`: `Secure`, `HttpOnly`,
`SameSite=Strict`) that lasts `panel.session_days`. There is no list of sessions on the
server: signing out clears the cookie in that browser, and a copied cookie stays valid until
it expires.

**To sign everybody out at once:** delete `config/panel/secret.key` and restart the panel. It
makes a new key, and every cookie signed with the old one is worth nothing. A new password
does the same.

## What it does

| Page | What it is |
|---|---|
| Documents | Every document, grouped by host name and newest first: title, link, on, off or timed (with its time), on the list page or not, size, date, opens. A card opens its document, and has its own button to copy the link |
| New document | Upload a PDF and choose its settings |
| One document | Its link with a copy button; its state and opens with on / off, a time to switch itself on, and pin to the top of the list page; its settings; a new file; delete |
| Trash | What was deleted or replaced, with the day each entry is removed for good |
| Log | The last 200 things that were done, newest first, in the panel's language and with the document's title |

The settings of a document:

| Setting | Detail |
|---|---|
| The file | A PDF, up to `panel.upload_max_mb` |
| Title | 1 to 120 characters |
| Public name | One of `hosts:` |
| Address | Typed by you: small letters, digits, `-`, `_` and `.`, in parts with `/` between them, at most 200 characters; `/` alone is the host name itself. No other document of that public name may have it, switched on or off. Without an address nothing is saved |
| How it opens | In the browser, or as a download |
| Short description, video link | Optional; shown on the document's card on the list page |
| On the list page | "No" also asks search engines to leave the document out |
| When it opens | Now; at a time you choose; or not yet (switched off: the address answers "not found", nothing is deleted) |

- **The address rule is the panel's.** It is asked of an address that is typed new. A document
  keeps the address it has, also one made by hand that the form would not take (a capital
  letter, a space, an accent), and its other settings can be saved; the rule speaks when that
  address is changed. `route.yaml` itself takes more ([[Configuration]]).
- Until 2.3 the panel could make a "secret address" of 22 random characters. Such a document
  is served as before: its address is an address like any other, and can be changed.
- **The name a reader's browser saves the file under** is not a setting of the panel: it is
  the name of the file that was uploaded, and after a replacement the name of the new file.
  Until 2.4 a field asked for it. A name that was typed there stays until the file is
  replaced; `filename` in `route.yaml` can still be set by hand ([[Configuration]]). The
  title a browser's tab shows for a PDF is the one written inside the PDF itself, which
  pdftunnel does not change.
- Every setting is a plain field of both forms. With one name in `hosts:`, the public name is
  not asked for.
- An upload is read as it arrives and written straight to disk: it is never held in memory.
  A file that is not a PDF is refused at its first bytes, one that is too big at the byte that
  passes the limit, and a mistake in a text field before the file is read.
- An upload that stops arriving is ended: when no byte comes for 60 seconds, the panel answers
  `408`, closes the connection and removes what had arrived. A slow upload that keeps arriving
  is never cut.
- A new document is there for visitors within 2 seconds.
- After a file was replaced, the page says how long Cloudflare may still show the old one.
- The number of **opens** is the number of requests for the whole file that reached pdftunnel.
  With Cloudflare's cache on, repeated views within `cache.max_age` are answered by Cloudflare
  and are not counted.
- Up to three documents per list page can be pinned to its top ([[The list page]]).
- The panel opens in `panel.language`; a link in the footer switches between Spanish and
  English.

## A document that opens at a time

Upload it and set it up as any other, and choose "At a time I choose": the day and the time are asked for then.
It is saved switched on with that moment in its `route.yaml` (`starts_on`), and until then it
is a switched-off document for every visitor: "not found", on no list page. At its moment
the public container opens it by itself, within 2 seconds, and it is on the list page.
Nothing has to run at that moment but the public container, and the panel may be stopped.

- **The time is the one your own clock shows.** The page names your browser's time zone next
  to the fields; the small script reads it from the browser, and the server works out the
  moment with the time zone data of the image. Afterwards the page shows the moment again in
  your browser's zone, worked out by the browser itself: it should read what you typed.
  Without the script the choice is not offered, because nothing would say which zone the time
  is in, and a page shows the moment in UTC, marked UTC.
- **The night the clocks change.** A time that does not exist that night (in Spain, 02:00 to
  02:59 on the last Sunday of March; an hour earlier in the Canaries) is refused, and so is a
  time that comes twice (the same hour on the last Sunday of October). Choose a time before
  or after that hour. A time that has passed is refused too.
- **Stored in UTC.** A change of the clocks between the day you set it and the day it opens
  moves nothing: the day that was chosen decides.
- **On the document's page:** the state "Timed" with its time; "Switch on now" opens it at
  once; "Switch off" switches it off and takes the time away; "Change the time" sets another.
  A document that is switched off can be given a time there too.
- **Its address is its own from that day:** no other document can be switched on at it or
  given it. And a timed start cannot take the address of a document that is switched on: to
  put a new file under a running address, replace the file.
- A save of its settings, a new file and the trash keep the time. On a list page ordered by
  date it counts from its start, so it is the newest when it opens.
- The host's clock decides the moment, not the container's `TZ`.

What the panel does not edit:

- **Folder documents** (`dir:`): shown, marked "made by hand". They can be switched on and
  off and deleted; they are made and filled by hand.
- **A file that is not a PDF:** a document made by hand may name any file
  (`file: notes.txt`). Its settings can be changed in the panel, but its file is replaced by
  hand: the panel only takes PDFs, a replacement keeps the name the file is stored under, and
  that name decides the content type. A name that ends in `.pdf`, in any case, is replaced in
  the panel like every other.
- **Broken documents:** shown with the problem in plain words. The only button moves them to
  the trash.
- **`access: true`:** shown with a mark; the panel keeps the value. It is set by hand in
  `route.yaml`.
- `config.yaml` and `site/pages.yaml`: never written by the panel.

The panel rewrites a document's `route.yaml` when it saves it: comments in a hand-made file
are lost then.

## The trash

Deleting a document moves its whole folder to the trash. Replacing a file moves the old file
there. Both can be brought back from the Trash page for `panel.trash_days` days (30 by
default; with 0 nothing is kept).

- A document comes back under its old address. If another switched-on document has that
  address by then, it comes back switched off, and the page says why.
- An old file comes back in place of the current one, which goes to the trash in its turn.
- The trash is `config/routes/.trash/`, inside `routes/` on purpose: a delete and a restore
  are one rename each, and a rename does not cross two mounts. The public container can read
  that folder and never serves it: a folder whose name starts with a dot is not a document.
- Once a day, and at its start, the panel removes entries that are older than
  `panel.trash_days`, and what an interrupted upload left in `routes/.incoming/`.

## The log

`config/panel/actions.log`: one JSON object per line, also written to the container's log.

```json
{"time": "2026-12-06T17:49:14Z", "action": "create", "id": "price-list-k3f9", "address": "203.0.113.9", "detail": "docs.example.com"}
```

`action` is one of `login`, `login_failed`, `logout`, `create`, `update`, `replace`, `enable`,
`disable`, `schedule` (a time was set; `detail` holds it in UTC), `delete`, `restore`,
`purge`, `pin`, `unpin`. `detail` says which settings changed; it never holds a
password or a cookie. When the file passes 1 MiB it is renamed to `actions.log.1`, and one old
file is kept.

## The folders

Both containers run as the same user. The panel sets the modes of what it writes: files
0644, folders 0755, `panel/secret.key` 0600.

| Folder | `pdftunnel` (public) | `pdftunnel-panel` | Mount in the public / the panel |
|---|---|---|---|
| `config.yaml` | reads | reads | read-only / read-only |
| `custom.css` | reads | does not touch | read-only / none |
| `site/` | reads | reads `pages.yaml` only | read-only / read-only |
| `routes/`, with `.incoming/` and `.trash/` | reads, never serves the two dot folders | reads and writes | read-only / read-write |
| `state/` | reads and writes | reads (to show the opens) | read-write / read-only |
| `panel/` | does not touch | reads and writes | none / read-write |

The panel refuses to start, with one clear line each, without `panel.host`, without a
password hash or with one that cannot be read as such, and when `routes/` or `panel/` cannot
be written (`routes/ is not writable by user 1000`). `pdftunnel check-config` says the same
lines without starting anything.

## Stopping

`docker stop` ends the panel with exit code 0. An upload that is still arriving is cut after
5 seconds; what it had written is removed.
