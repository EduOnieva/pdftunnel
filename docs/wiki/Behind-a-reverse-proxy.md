# Behind a reverse proxy

By default the public container runs its own cloudflared. With `TUNNEL_MODE=external` it runs
none: something else carries the requests in. That is a shared cloudflared container that
serves several applications, or a reverse proxy, or both in a row.

| | `TUNNEL_MODE=builtin` (default) | `TUNNEL_MODE=external` |
|---|---|---|
| cloudflared | started and supervised | not started; `TUNNEL_TOKEN` is not needed |
| Default `WEB_BIND` | `127.0.0.1` | `0.0.0.0` |
| `/healthz` | 200 only while the tunnel is connected | 200 while the web server answers |
| The visitor's address | Cloudflare's `Cf-Connecting-Ip` header | see below |

In `external` mode pdftunnel listens inside a private Docker network and publishes no port
itself. It opens no connection of its own, so it runs in a container that cannot reach the
internet. One exception: a document with `access: true`, whose check fetches Cloudflare's
public keys; without a way out that document answers `403`.

## Two rules for whatever stands in front

1. **It hands the visitor's `Host` header on unchanged.** pdftunnel picks the documents by it,
   and the panel compares it whole with `panel.host`. `X-Forwarded-Host` is never read. Caddy
   does so by default; for another proxy, read its own documentation.
2. **Nothing else is needed.** pdftunnel answers every method but `GET` and `HEAD` with `405`
   by itself, and it never answers with a redirect, so it reads no `X-Forwarded-Proto`. A
   request without any `X-Forwarded-*` header is served like every other one.

For the panel, a third: a limit that the proxy puts on the size of a request must be above
`panel.upload_max_mb`.

One thing is left to what stands in front: a connection that is opened and never sends its
request. Neither process ends such a wait by itself. Once a request is there, they do: the
public side reads no body at all, and the panel ends a request whose body stops arriving for
60 seconds.

## An example with Caddy

Tried on 6 December 2026 with the image `caddy:2` and Caddy's own test certificate: the
documents, a sign-in to the panel and an upload all went through it.

```yaml
services:
  pdftunnel:
    image: eduonieva/pdftunnel:latest
    restart: unless-stopped
    security_opt: [no-new-privileges:true]
    cap_drop: [ALL]
    read_only: true
    tmpfs: [/tmp]
    mem_limit: 512m
    volumes:
      - ./config/config.yaml:/config/config.yaml:ro
      - ./config/site:/config/site:ro
      - ./config/routes:/config/routes:ro
      - ./config/state:/config/state
    environment:
      - TUNNEL_MODE=external
      - TRUSTED_PROXIES=172.30.0.2
    networks:
      proxy:
        ipv4_address: 172.30.0.3

  caddy:
    image: caddy:2
    restart: unless-stopped
    ports:
      - "443:443"
    volumes:
      - ./Caddyfile:/etc/caddy/Caddyfile:ro
      - caddy_data:/data
    networks:
      proxy:
        ipv4_address: 172.30.0.2

networks:
  proxy:
    ipam:
      config:
        - subnet: 172.30.0.0/24

volumes:
  caddy_data:
```

```
docs.example.com {
	reverse_proxy pdftunnel:8080
}
```

The panel goes behind the same kind of proxy, on an address that only your private network
reaches ([[The panel]]): its service gets the same `TRUSTED_PROXIES` line, and the proxy a
second block for `panel.host` that leads to `pdftunnel-panel:8080`.

With a shared cloudflared container in place of Caddy, the tunnel entry's service is
`http://pdftunnel:8080`, and the two containers share a Docker network.

## The visitor's address

The address is used for the access log, the panel's log and the panel's sign-in limit, and
for nothing else. Two settings, read by both containers, each with its own values:

- `TRUSTED_PROXIES`: the addresses or networks whose word is believed, with commas.
- `CLIENT_IP_HEADER`: the header that carries the visitor's address. Default
  `x-forwarded-for`.

The rule: when the sender of the request is one of `TRUSTED_PROXIES`, the address is the
**last** value of that header, the one the trusted proxy wrote. In every other case, and when
the header is missing or is not an address, it is the sender itself. With `TRUSTED_PROXIES`
empty no header is believed, with one exception: the public container with its own cloudflared
reads `Cf-Connecting-Ip`, because there only cloudflared can reach it. The panel never
believes that header by itself.

**One hop** (visitor > proxy > pdftunnel): set `TRUSTED_PROXIES` to the proxy's address, as in
the example. Caddy ignores an `X-Forwarded-For` that a visitor sends and writes the address it
saw; that is the last value.

**Two hops** (visitor > Cloudflare > cloudflared > proxy > pdftunnel): the last value is now
the connector, for every visitor. Two ways out, and the choice belongs to whoever runs the
proxy:

- The proxy works out the visitor's address itself and writes it as the last value of the
  header. Then nothing changes here. Take this way when the proxy can also be reached without
  Cloudflare.
- `CLIENT_IP_HEADER=cf-connecting-ip`. Cloudflare advises that header over `X-Forwarded-For`,
  and Caddy hands it on unchanged. **Use it only when every request to the proxy comes through
  Cloudflare:** a visitor who reaches the proxy another way can write that header himself, and
  the proxy hands it on. The header is still believed only from `TRUSTED_PROXIES`.

A panel whose visitors reach its proxy directly keeps the default header. What matters there
is that `TRUSTED_PROXIES` is set at all: without it every visitor has the proxy's address,
and five wrong passwords by anyone lock everyone out for 15 minutes.

`TRUSTED_PROXIES` is plain text with commas: `172.30.0.2, 10.0.0.0/8`. A network is written
under its own first address: `172.30.0.7/24` is refused, with a line that names both ways
out.

## The log line

```
203.0.113.9 GET docs.example.com/price-list 200 48211B 3ms
```

The host name is the one that was matched, in lower case; the path is as it came over the
wire, still percent-encoded, so an address can never write a second line into the log.
