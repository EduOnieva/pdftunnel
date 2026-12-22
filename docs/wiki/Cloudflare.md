# Cloudflare

Everything on the Cloudflare side. You need a domain on Cloudflare (any plan, Free included)
and a Zero Trust account, which is free for this use. The names of the screens below were read
in Cloudflare's documentation on 6 December 2026; the dashboard changes its labels now and
then.

## The tunnel

1. [Zero Trust](https://one.dash.cloudflare.com/) > *Networking* > *Tunnels* > *Create a
   tunnel* > *Cloudflared*. Name it, for example `pdftunnel`.
2. The next screen shows install commands for several platforms. Each ends in
   `--token eyJ...`; that string is `TUNNEL_TOKEN`. Ignore the rest of the command: the
   container runs cloudflared itself.
3. On the tunnel's *Routes* tab, *Add route* > *Published application*, once **per host name**
   of `hosts:`: the subdomain and domain (`docs.example.com`), **path empty**, service URL
   `http://localhost:8080`. Older screens call this a *Public hostname*.
4. Save. Once the container is running, the tunnel shows *Healthy*.

Three things to keep straight:

- **One entry per host name, with an empty path.** pdftunnel decides by the host name and the
  address which document to send, so the path patterns that a 1.x set-up needed are no longer
  used. If your entries have a path, remove it: open each entry and empty its *Path* field. A
  new document then needs nothing at Cloudflare.
- **Leave "HTTP Host Header" unset** in the entry's HTTP settings. That setting replaces the
  `Host` header on the way in, and pdftunnel reads the host name from it.
- **The service is `http://localhost:8080`**, the container's own loopback. `0.0.0.0` is an
  address to listen on, not one to connect to.

**No entry may lead to the panel's container.** The panel's name may have an entry that leads
elsewhere, for example to a page that refuses. See [[The panel]].

The token identifies the tunnel to Cloudflare; whoever has it can run a connector for your
host names. Rotate it from the tunnel's page if it leaks, and update `.env`.

A harmless line: behind a DNS blocklist cloudflared may log an error about
`pqtunnels.cloudflareresearch.com`. Cloudflare lists that name as optional: without it
cloudflared "will still run correctly".

A tip: under *Alerts* in the Cloudflare dashboard, the **Tunnel Health Alert** sends an
e-mail when the tunnel's state changes.

## The cache

**The ending of the address decides.** Cloudflare caches by the file ending of the URL, not
by the content type: `/price-list.pdf` is cached, `/price-list` is not. The response header
`cf-cache-status` shows it: `HIT` or `MISS` for an address Cloudflare caches, `DYNAMIC` for
one it does not look up at all. HTML is not cached by default either.

Three facts follow:

1. An address without a file ending, which is what the panel makes, is **not cached** unless a
   rule says so.
2. One **Cache Rule** per host name makes every address eligible.
3. Without that rule, `cache.max_age` only reaches the visitor's own browser, and "purge the
   URL" does nothing, since nothing is stored.

### The Cache Rule

*Your domain* > the *Cache Rules* page > *Create rule*, and *Deploy* at the end:

- **When:** the host name equals `docs.example.com`.
- **Then:** *Eligible for cache*.
- **Edge TTL:** *Use cache-control header if present, bypass cache if not*.

That choice of Edge TTL matters. Not the second one ("...use default Cloudflare caching
behavior if not"): with it Cloudflare falls back to its own times for an answer without the
header. And never the third ("Ignore cache-control header and use this TTL"): documents behind
Access send `private, no-store`, and that must be obeyed. pdftunnel puts a `Cache-Control` on
every answer, "not found" included, so the first choice always has a header to read.

What the rule gives: documents are served from a Cloudflare location near the visitor, and
some cover while your server is away for a moment. It is not a promise: Cloudflare may drop a
copy at any time.

What it costs:

- **The counters.** A view answered from Cloudflare's copy never reaches pdftunnel, so it is
  not counted ([[Operations]]).
- **The old file after a replacement,** for up to `cache.max_age` seconds. To be immediate:
  *Caching* > *Configuration* > *Purge Cache* > *Custom Purge* > *URL*.

`max_age: 0` sends `no-cache`: Cloudflare then asks the container at every visit, with a
small `304` answer when the file has not changed.

**A document with a start time** needs nothing here. Until its moment its address answers
"not found" with `no-store`, which Cloudflare never keeps, and the list page is sent with
`no-cache`, which Cloudflare asks for again at every visit. So at its moment the document
opens and is on the page at once. The one way to spoil it is a rule that does not listen to
those headers: the Edge TTL choice "Ignore cache-control header and use this TTL", or a
"Status Code TTL" for `404`. (Cloudflare's pages on Cache-Control and on the settings of a
Cache Rule, read on 22 December 2026.)

One sentence on the query string: Cloudflare stores a copy per query string
(`/price-list?x=1`, `?x=2`, ...) unless the rule's cache key ignores it, if your plan offers
that setting.

## Search engines and crawlers

A document that is not `listed` answers with `X-Robots-Tag: noindex`: a request to search
engines to leave it out of their results. It is not a lock, and AI crawlers are handled at
Cloudflare (*Security* > *Settings* > *AI Crawler and Agent access policies*), not here. An
address that is hard to guess is not a lock either: whoever has the link opens the document.

## Cloudflare Access

For a document that must sit behind a login. In the panel this is not a setting: write
`access: true` into the document's `route.yaml` by hand.

1. Zero Trust > *Access controls* > *Applications* > *Create new application* >
   *Self-hosted and private*.
2. *Add public hostname*: your host name, and a path if only part of it is protected.
3. Add a policy: *Allow*, with the rule that fits (e-mails, an e-mail domain, a login method).
4. Save, then *Edit* the application: under *Additional settings*, copy the *Application
   Audience (AUD) Tag*.
5. In `config.yaml`:

   ```yaml
   access:
     team_domain: myteam.cloudflareaccess.com
     audience: "<the AUD tag>"
   ```

Cloudflare now shows a login page before anything under the application's path reaches the
container, and adds a `Cf-Access-Jwt-Assertion` header to the requests it lets through.
pdftunnel verifies that token for every document with `access: true`: its signature against
the team's public keys (fetched from `https://<team_domain>/cdn-cgi/access/certs` and cached),
its expiry, the issuer and the audience. A request without a valid token gets a `403` even if
it somehow reached the container, which is what makes a forgotten policy safe.

Three things to keep straight:

- The Access application's path and the documents marked `access: true` should cover the same
  addresses. A document with `access: true` outside the application is always `403`, since
  Cloudflare never adds the token there.
- **One audience.** `access.audience` holds one value, so every host name with `access: true`
  documents must be under the same Access application.
- A document with `access: true` and no `access:` settings is a broken document: it is never
  served without the check.

`/api/status` accepts an Access login as well, so a browser that is logged in can open it
without the bearer token when the application covers `/api`.
