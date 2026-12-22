# Troubleshooting

Start with `docker logs pdftunnel` and `docker logs pdftunnel-panel`, then
`docker exec pdftunnel pdftunnel check-config` (it prints every address, the unlisted ones too). The
lines below are the ones people ask about.

## At startup

**`TUNNEL_TOKEN is not set: the token of the Cloudflare Tunnel is required`**
The variable is empty or missing. With `.env`, the file must sit next to the compose file and
the line must be `TUNNEL_TOKEN=eyJ...`. `docker compose config` shows what Compose resolved.
A container that runs without its own cloudflared needs `TUNNEL_MODE=external` instead.

**`config.yaml: routes: moved to routes/<id>/route.yaml in 2.0; run "pdftunnel migrate"`**
The folder is a 1.x folder under a 2.0 image, most often after a pull of `latest`. Pin the
image to `1.1`, then follow [[Upgrading]].

**`Configuration error:` and lines such as `hosts[1]: must be a host name ...`**
Every problem of `config.yaml` is listed with its place in the file. Fix and start again.
While running, the same mistake is logged as `config.yaml not reloaded, keeping the previous
one` and the last good configuration stays in use.

**`cannot read /config/config.yaml: Is a directory`**
The container was started before the file existed, and Docker made a folder in its place.
Stop, remove that folder, write the file ([[Installation]], *Before the first start*), start
again.

**`cannot create /config/state: ...`, `request counters are kept in memory only`**
The public container cannot write `state/`: the mount is missing, or the folder belongs to
another user. Documents are still served; the counts are lost at the next stop.

**The panel does not start: `admin` and one line each**
- `panel.host is not set in config.yaml`: give the panel its name.
- `PANEL_PASSWORD_HASH is not set`: the compose file does not hand the hash in, or the file
  is empty.
- `FILE__PANEL_PASSWORD_HASH points to an unreadable file`: the secret's file is missing, or
  the containers' user cannot read it (`chmod a+r panel_password_hash`).
- `PANEL_PASSWORD_HASH is not a line of pdftunnel hash-password`: the file holds something
  else. It must hold the line that `hash-password` printed, not the password.
- `routes/ is not writable by user 1000`, `panel/ is not writable by user 1000`: the folder
  belongs to another user, or its mount is read-only or missing.
- `panel/secret.key cannot be read or is not 32 bytes long`: delete the file; the panel makes
  a new one, and every session ends.

**`Cannot start: web server exited with 1`**
The port is in use inside the container's network namespace, which only happens with
`network_mode: host` or a shared namespace. Change `WEB_PORT`, and the tunnel entry's service
with it.

## The tunnel

**`ERR Provided Tunnel token is not valid`** then **`cloudflared exited with code 1;
restarting in 1s`**
The token is wrong or was refreshed in the dashboard. Copy it again from the tunnel's page.

**`Tunnel connecting`** for a long time, no `Registered tunnel connection`
cloudflared cannot reach Cloudflare: outbound port 7844, TCP and UDP, must be allowed. A
firewall or a DNS that resolves nothing inside the container are the usual causes.

**An error about `pqtunnels.cloudflareresearch.com`**
Harmless. A DNS blocklist stops that name; Cloudflare lists it as optional, and cloudflared
runs correctly without it.

**The host name shows Cloudflare's error 1033 or 502**
1033: the tunnel is not connected; see the lines above. 502: cloudflared is connected but
cannot reach the service. The tunnel entry's service must be `http://localhost:8080` (or
`WEB_PORT`).

**`/healthz` says 503 and Docker says unhealthy**
With its own cloudflared, the health check follows the tunnel's connection, not the web
server. The lines above apply.

## The documents

**An address answers "Not found"**
In order:

1. The host name is one of `hosts:`, and the document's `host:` is that name. A request under
   any other name is "not found", whatever the path.
2. The tunnel entry has an empty path, and its "HTTP Host Header" setting is unset
   ([[Cloudflare]]).
3. The path in the browser is exactly the document's `path`; a folder document needs the slash
   at its end.
4. The document is switched on (`enabled`), and not broken: the log says `routes/<id> is
   broken: ...` with the reason. A document with `starts_on` is "not found" until that
   moment; `pdftunnel list` shows it as `timed`, and `check-config` says `starts on` with the
   time in UTC. It opens by the host's clock.
5. Its folder's name is an id: `price-list-k3f9`, not `price-list`. The log says
   `routes/<name> is not a document` otherwise.
6. The file is there, the containers' user can read it (`chmod a+r`), and it is not a dotfile.
7. Two switched-on documents have the same address: the one whose id sorts first is served;
   the other is reported as broken. A document that is being served keeps its address
   against one with a start time.

`check-config` shows all of this in one line per document.

**A document I just uploaded is "Not found" for a moment**
The public container sees a new document within 2 seconds.

**`cf-cache-status: DYNAMIC`, and "purge the URL" changes nothing**
Cloudflare does not cache an address without a file ending, and it does not look at the
content type. Without the Cache Rule of [[Cloudflare]] nothing is stored there, so there is
nothing to purge, and `cache.max_age` only reaches the visitor's own browser.

**The old file keeps showing after a replacement**
With the Cache Rule on: Cloudflare's copy, for up to `cache.max_age` seconds (300 by
default). Purge the URL in the dashboard. Without the rule it is the browser's own copy: a
hard reload clears it.

**The counter is lower than the number of visitors**
With the Cache Rule on, views that Cloudflare answers from its copy never reach pdftunnel
([[Operations]], *Counters*).

**The browser downloads the PDF instead of showing it**
"As a download" is chosen (`disposition: attachment`), or the file is not a PDF. The type
comes from the file's ending.

**The name shows as `Cat%C3%A1logo.pdf`**
Accented names are sent in the RFC 5987 form (`filename*=utf-8''...`), which every current
browser decodes. A tool that shows the encoded form is reading the raw header.

**An edit of `config.yaml` never arrives**
The file is mounted as one file, and the editor or the deploy replaced it: the containers
still hold the old one. Restart both ([[Installation]], *Single-file mounts*). An edit that
does arrive is in use after 2 to 4 seconds.

## The list page

**`/` answers "Not found"**
The host name has no working block in `site/pages.yaml`. Search the log for `pages.yaml`:
each problem is one line with its place. `List pages: 0 working, 1 broken` says the same in
short.

**A document is not on the page**
It needs the tick "On the list page" (`listed: true`), it must be switched on, and its start
time, if it has one, must have come; its file must
be there, and it must belong to that host name. A folder document also needs `listing: true`.

**The logo or an icon is missing**
The file is not in `config/site/`, or its name is not a plain name with a picture's ending.
The log and `check-config` name it.

**The logo or an icon cannot be seen in the dark look (or in the light one)**
A picture is shown exactly as the file is, so a dark logo vanishes on a dark background and a
white icon on a light button. Give it a second file with `logo_dark` or `icon_dark`
([[The list page]]), or set `theme: light` or `theme: dark`.

**`logo_dark: needs logo as well`, or the page broke after `logo_dark` was added**
A dark picture needs its light one in the same block: `logo` for `logo_dark`, `icon` for
`icon_dark`. An image older than 2.1 does not know these two keys and reports the block as
broken: pull first, then add them.

**My own font does not show**
In this order: the image is 2.1 or newer (`pdftunnel --version`); the file is in
`config/site/` under a plain name ending in `.woff2`, and `/_pdftunnel/site/<name>` answers
200; `custom.css` names it as `url("site/<name>")`; and the font is not loaded from another
site, which every browser refuses here. The browser's console names what it refused.

**A change in `custom.css` does not arrive**
pdftunnel reads the file at every request, so the cause is outside it. A file mounted alone
(`./config/custom.css:/config/custom.css`) keeps its old content after an editor or a deploy
replaces it, until the container restarts: restart, or keep the stylesheet in
`config/site/custom.css`, which is in a folder mount. With both files there, the one in
`site/` is not used, and `check-config` says so. A browser may also still hold a picture or a
font for `cache.max_age` seconds.

**I want to see a page before its host name is public**
`docker exec pdftunnel pdftunnel print-page --host <name> > page.html`, then open the file
([[The list page]]).

## The panel

**The right password leads back to the sign-in page**
The panel is opened over plain `http://`. The cookie is `Secure`: a browser keeps it only over
HTTPS, or on `http://localhost`. Put an HTTPS proxy in front ([[The panel]]).

**Every address of the panel answers "Not found"**
The `Host` header is not `panel.host`. It is compared whole, the port included: a panel opened
at `https://files.example.com:8443` needs `panel.host: files.example.com:8443`. Or the proxy
replaces the header: it must hand it on unchanged.

**"Too many wrong passwords", and nobody typed one**
Behind a proxy without `TRUSTED_PROXIES`, every visitor has the proxy's address, so five
wrong passwords by anyone lock everyone out for 15 minutes. Set `TRUSTED_PROXIES` on the
panel to the proxy's address. A restart of the panel clears the count.

**"This page is too old. Open it again and try once more."**
The form was opened before the last sign-in, or in another browser. Open the page again.

**A large upload fails, a small one works**
The file is over `panel.upload_max_mb`, or the proxy in front has its own limit for the size
of a request: it must be above that number.

**"The upload stopped arriving and was not stored"**
No byte of the upload came for 60 seconds: the phone lost its network, or the browser was put
away. Nothing was stored; upload the file again. A slow upload that keeps arriving is never
ended by the panel. A proxy in front may have a shorter limit of its own, and then answers
with its own page.

**"The file could not be stored on the server"**
The disk is full, or `routes/` cannot be written. Nothing was changed; the panel's log has
one line with the reason.

## Access

**A document with `access: true` answers 403 after the Cloudflare login**
The log says why: `invalid Access token: Audience doesn't match` means `access.audience` is
not this application's AUD tag; `Invalid issuer` means `team_domain` is wrong; `no Access
token in the request` means the Access application does not cover this address, so Cloudflare
never added the token. In a container that cannot reach the internet the check cannot fetch
Cloudflare's keys, and the answer is 403 as well.

**`routes/<id> is broken: access: true needs access.team_domain and access.audience in
config.yaml`**
Fill in the `access:` settings. The document is never served without the check.

**`/api/status` answers 404**
Neither `API_TOKEN` nor the `access:` settings are there, so the endpoint is off. Set the
token.
