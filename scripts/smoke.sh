#!/usr/bin/env bash
# Smoke test of a built image: start it the way the compose file does (read-only, no
# capabilities, unprivileged user, a mount for each folder) with a bogus tunnel token and a
# mapped port, fetch documents under their host names, check the headers and the endpoints,
# then stop it and expect a clean exit.
set -euo pipefail

IMAGE="${1:-pdftunnel:dev}"
NAME="pdftunnel-smoke-$$"
PANEL_NAME="pdftunnel-smoke-panel-$$"
WORK="$(mktemp -d)"
trap 'docker rm -f "$NAME" "$PANEL_NAME" >/dev/null 2>&1 || true; rm -rf "$WORK" 2>/dev/null || true' EXIT

HOST=docs.example.com
LIST=list.example.org    # has a list page
BARE=bare.example.net    # has neither a list page nor a document at /
PANEL_HOST=panel.example.com
CONFIG="$WORK/config"
mkdir -p "$CONFIG/routes" "$CONFIG/state" "$CONFIG/site" "$CONFIG/panel"
cat > "$CONFIG/config.yaml" <<YAML
hosts:
  - $HOST
  - $LIST
  - $BARE
panel:
  host: $PANEL_HOST
YAML
cat > "$CONFIG/site/pages.yaml" <<YAML
$LIST:
  title: Smoke guides
  logo: logo.png
YAML
printf '\x89PNG\r\n\x1a\n' > "$CONFIG/site/logo.png"
document() {  # id, then the lines of its route.yaml
  local id="$1"; shift
  mkdir -p "$CONFIG/routes/$id"
  printf '%s\n' "$@" > "$CONFIG/routes/$id/route.yaml"
}
document catalogue-k3f9 "host: $HOST" "path: /" "file: catalogue.pdf" 'filename: "Catálogo.pdf"' "listed: true"
printf '%%PDF-1.4\n%%%%EOF\n' > "$CONFIG/routes/catalogue-k3f9/catalogue.pdf"
printf '%%PDF-1.4\n%%%%EOF\n' > "$CONFIG/routes/catalogue-k3f9/old.pdf"
document docs-d0c5 "host: $HOST" "path: /docs/" "dir: files" "listing: true" "listed: true"
mkdir -p "$CONFIG/routes/docs-d0c5/files/manuals" "$CONFIG/routes/docs-d0c5/files/.git"
printf 'hello\n' > "$CONFIG/routes/docs-d0c5/files/a.txt"
printf 'inside\n' > "$CONFIG/routes/docs-d0c5/files/manuals/b.txt"
# Made by hand: a link to a file, and a link to a folder that leaves the document
ln -s a.txt "$CONFIG/routes/docs-d0c5/files/now.txt"
ln -s ../../catalogue-k3f9 "$CONFIG/routes/docs-d0c5/files/out"
document secret-x9y8 "host: $HOST" "path: /secret-k7f3q9x2" "file: s.pdf"
printf '%%PDF-1.4\n%%%%EOF\n' > "$CONFIG/routes/secret-x9y8/s.pdf"
document off-0ff1 "host: $HOST" "path: /off" "file: o.pdf" "listed: true" "enabled: false"
printf '%%PDF-1.4\n%%%%EOF\n' > "$CONFIG/routes/off-0ff1/o.pdf"
document listed-l1s7 "host: $LIST" "path: /listed-guide" "file: l.pdf" "title: The listed guide" "listed: true"
printf '%%PDF-1.4\n%%%%EOF\n' > "$CONFIG/routes/listed-l1s7/l.pdf"
document hidden-h1d3 "host: $LIST" "path: /hidden-guide" "file: h.pdf" "title: The hidden guide"
printf '%%PDF-1.4\n%%%%EOF\n' > "$CONFIG/routes/hidden-h1d3/h.pdf"
# Things made by hand that must break one document only, or serve nothing: a day that does not
# exist, a file that is a link to its own route.yaml, a picture name that leads to pages.yaml
document dated-d4t3 "host: $HOST" "path: /dated" "file: d.pdf" "created: 2026-02-30"
printf '%%PDF-1.4\n%%%%EOF\n' > "$CONFIG/routes/dated-d4t3/d.pdf"
document linked-l1nk "host: $HOST" "path: /linked" "file: doc.pdf"
ln -s route.yaml "$CONFIG/routes/linked-l1nk/doc.pdf"
ln -s pages.yaml "$CONFIG/site/link.png"
chmod -R a+rwX "$CONFIG"
# Every run as the caller's own user, the way the compose file's `user:` override does, so
# what the container writes (state/) is owned by the caller and can be cleaned up
AS_ME="--user $(id -u):$(id -g)"
# The public container's mounts: it reads the settings and the documents, and writes its state
MOUNTS="-v $CONFIG/config.yaml:/config/config.yaml:ro -v $CONFIG/site:/config/site:ro -v $CONFIG/routes:/config/routes:ro -v $CONFIG/state:/config/state"

echo "== --version, check-config"
VERSION="$(grep -m1 '^version = ' "$(dirname "$0")/../pyproject.toml" | sed 's/version = "\(.*\)"/\1/')"
# A server's own update job reads this line: the program's name, a space, the version
[ "$(docker run --rm $AS_ME "$IMAGE" --version)" = "pdftunnel $VERSION" ] \
  || { echo "FAIL: --version does not print 'pdftunnel $VERSION'" >&2; exit 1; }
CHECK="$(docker run --rm $AS_ME $MOUNTS "$IMAGE" check-config)"
echo "$CHECK"
grep -q 'dated-d4t3  \[broken: route.yaml: not valid YAML' <<<"$CHECK" \
  || { echo "FAIL: a day that does not exist is not one broken document" >&2; exit 1; }
grep -q 'linked-l1nk .*file missing' <<<"$CHECK" \
  || { echo "FAIL: a file linked to route.yaml counts as there" >&2; exit 1; }

echo "== start"
docker run -d --name "$NAME" $AS_ME \
  --read-only --tmpfs /tmp --cap-drop ALL --security-opt no-new-privileges:true \
  $MOUNTS \
  -e TUNNEL_TOKEN=bogus -e API_TOKEN=smoke -e WEB_BIND=0.0.0.0 -p 127.0.0.1::8080 \
  "$IMAGE" >/dev/null
PORT="$(docker port "$NAME" 8080 | head -1 | sed 's/.*://')"
BASE="http://127.0.0.1:$PORT"
for _ in $(seq 1 50); do
  curl -fs -o /dev/null "$BASE/_pdftunnel/app.css" && break
  sleep 0.2
done

fail() { echo "FAIL: $*" >&2; docker logs "$NAME" >&2; exit 1; }
# The whole log first, then the search. `docker logs | grep -q` ends grep at its first match;
# docker then dies on the closed pipe, and with pipefail a line that is there reads as missing
logged() { grep -q -- "$1" <<<"$(docker logs "$NAME" 2>&1)"; }
get() { curl -s -H "Host: $HOST" "$@"; }
code() { get --path-as-is -o /dev/null -w '%{http_code}' "$BASE$1"; }

echo "== the file"
HEADERS="$(get -D - -o "$WORK/got.pdf" "$BASE/")"
grep -qi '^HTTP/1.1 200' <<<"$HEADERS" || fail "GET / is not 200: $HEADERS"
grep -qi '^content-type: application/pdf' <<<"$HEADERS" || fail "content-type"
grep -qi "^content-disposition: inline; filename\*=utf-8''Cat%C3%A1logo.pdf" <<<"$HEADERS" || fail "disposition"
grep -qi '^cache-control: public, max-age=300' <<<"$HEADERS" || fail "cache-control"
grep -qi '^x-content-type-options: nosniff' <<<"$HEADERS" || fail "nosniff"
grep -qi '^x-robots-tag:' <<<"$HEADERS" && fail "x-robots-tag on a listed document"
grep -qi '^server:' <<<"$HEADERS" && fail "server header present"
cmp -s "$WORK/got.pdf" "$CONFIG/routes/catalogue-k3f9/catalogue.pdf" || fail "body differs"
[ "$(get -o /dev/null -w '%{http_code}' -H 'Range: bytes=0-3' "$BASE/")" = 206 ] || fail "range"

echo "== an unlisted document asks search engines to stay away"
get -D - -o /dev/null "$BASE/secret-k7f3q9x2" | grep -qi '^x-robots-tag: noindex' || fail "x-robots-tag"

echo "== what must not be served"
# The last five: a broken document, a link to route.yaml, two other spellings of an address
# that exists (an encoded tab, an encoded line break), a link to pages.yaml
for path in /old.pdf /catalogue.pdf /route.yaml /catalogue-k3f9/catalogue.pdf /docs/../old.pdf /off /nope \
    /dated /linked /secret-k7f3%09q9x2 /docs/a.txt%0A /_pdftunnel/site/link.png; do
  status="$(code "$path")"
  [ "$status" = 404 ] || fail "$path returned $status"
done
status="$(curl -s -o /dev/null -w '%{http_code}' -H 'Host: nope.example.com' "$BASE/")"
[ "$status" = 404 ] || fail "a host name that is not in hosts: returned $status"
# What no route takes gets the same "Not found": a line break in the middle of an address, and
# a request target that is not a path
[ "$(get --path-as-is "$BASE/secret%0A-k7f3q9x2")" = "Not found" ] || fail "a line break in the middle of an address"
[ "$(get --request-target 'http://other.example/x' "$BASE/")" = "Not found" ] || fail "a request target that is not a path"
not_found="$(get -D - -o /dev/null "$BASE/nope")"
grep -qi '^cache-control: no-store' <<<"$not_found" || fail "no Cache-Control on not found"
status="$(get -o /dev/null -w '%{http_code}' -X POST "$BASE/")"
[ "$status" = 405 ] || fail "POST returned $status"

echo "== list pages and the pictures of site/"
# The page as one file: nothing but the page on stdout, the logo inside it
PRINTED="$(docker run --rm $AS_ME $MOUNTS "$IMAGE" print-page --host "$LIST")"
[ "${PRINTED:0:15}" = '<!doctype html>' ] || fail "print-page does not start with the page: ${PRINTED:0:80}"
grep -q 'src="data:image/png;base64,' <<<"$PRINTED" || fail "print-page: the logo is not inside the file"
grep -q "href=\"https://$LIST/listed-guide\"" <<<"$PRINTED" || fail "print-page: no whole address on the card"
docker run --rm $AS_ME $MOUNTS "$IMAGE" print-page --host "$BARE" >/dev/null 2>&1 \
  && fail "print-page gave a page for a host name without one"
PAGE="$(curl -s -H "Host: $LIST" "$BASE/")"
grep -q '<h1>Smoke guides</h1>' <<<"$PAGE" || fail "no list page under $LIST: $PAGE"
grep -q 'The listed guide' <<<"$PAGE" || fail "the listed document is not on the page"
grep -q 'The hidden guide' <<<"$PAGE" && fail "an unlisted document is on the page"
grep -q 'src="/_pdftunnel/site/logo.png"' <<<"$PAGE" || fail "the logo is not on the page"
status="$(curl -s -o /dev/null -w '%{http_code}' -H "Host: $BARE" "$BASE/")"
[ "$status" = 404 ] || fail "a host name without a block answered / with $status"
[ "$(code /_pdftunnel/site/logo.png)" = 200 ] || fail "a picture of site/ is not served"
[ "$(code /_pdftunnel/site/pages.yaml)" = 404 ] || fail "pages.yaml is served"
# The stylesheet in site/, the folder mount: it arrives while running, with no restart
[ "$(code /_pdftunnel/custom.css)" = 404 ] || fail "a stylesheet that is not there is served"
printf 'h1{color:#C2185B}\n' > "$CONFIG/site/custom.css"
[ "$(get "$BASE/_pdftunnel/custom.css")" = 'h1{color:#C2185B}' ] || fail "site/custom.css is not served"
curl -s -H "Host: $LIST" "$BASE/" | grep -q 'href="/_pdftunnel/custom.css"' \
  || fail "the page does not name the stylesheet"
[ "$(code /_pdftunnel/site/custom.css)" = 404 ] || fail "site/ serves something that is no picture"
# A font for that stylesheet: served with its type, and the pages allow it
printf 'wOF2' > "$CONFIG/site/round.woff2"
FONT="$(get -D - -o /dev/null "$BASE/_pdftunnel/site/round.woff2")"
grep -qi '^content-type: font/woff2' <<<"$FONT" || fail "a font of site/ is not served as one: $FONT"
ln -s pages.yaml "$CONFIG/site/link.woff2"
[ "$(code /_pdftunnel/site/link.woff2)" = 404 ] || fail "a font name that leads to pages.yaml is served"
curl -s -D - -o /dev/null -H "Host: $LIST" "$BASE/" | grep -qi "^content-security-policy: .*font-src 'self'" \
  || fail "the list page does not allow its own fonts"
logged 'List pages: 1 working, 0 broken' || fail "no List pages line"

echo "== listing, health, status"
get "$BASE/docs/" | grep -q 'href="/docs/a.txt"' || fail "listing"
# A folder inside has its row and a listing of its own; a dot folder and a link that leaves
# the document have neither, and nothing is redirected to the address with its slash
LISTING="$(get "$BASE/docs/")"
grep -q 'href="/docs/manuals/"' <<<"$LISTING" || fail "the folder inside is not in the listing"
grep -q -e '\.git' -e 'href="/docs/out/"' <<<"$LISTING" && fail "the listing shows a dot folder or a link that leaves"
INSIDE="$(get "$BASE/docs/manuals/")"
grep -q 'href="/docs/manuals/b.txt"' <<<"$INSIDE" || fail "the listing of a folder inside: $INSIDE"
grep -q 'href="/docs/"' <<<"$INSIDE" || fail "no link up in the listing of a folder inside"
for path in /docs/manuals /docs/.git/ /docs/out/ /docs/out/catalogue.pdf /docs/manuals/../ /docs/a.txt/; do
  status="$(code "$path")"
  [ "$status" = 404 ] || fail "$path returned $status"
done
# Behind a link made by hand the reader saves the name that was asked
get -D - -o /dev/null "$BASE/docs/now.txt" | grep -qi '^content-disposition: inline; filename="now.txt"' \
  || fail "the saved name behind a link"
[ "$(code /healthz)" = 503 ] || fail "healthz should be 503 with a bogus token"
[ "$(code /api/status)" = 401 ] || fail "status without token"
STATUS="$(get -H 'Authorization: Bearer smoke' "$BASE/api/status")"
grep -q '"state": *"\(down\|connecting\)"' <<<"$STATUS" || fail "tunnel state: $STATUS"
grep -q '"id": *"catalogue-k3f9"' <<<"$STATUS" || fail "documents in status"
docker exec "$NAME" pdftunnel healthcheck && fail "healthcheck should fail" || true

echo "== the log names the host in lower case"
status="$(curl -s -o /dev/null -w '%{http_code}' -H 'Host: DOCS.Example.COM' "$BASE/docs/a.txt")"
[ "$status" = 200 ] || fail "a Host header in upper case returned $status"
# The name written in full, with its dot, is the same name; with two dots it is not
status="$(curl -s -o /dev/null -w '%{http_code}' -H 'Host: docs.example.com.' "$BASE/docs/a.txt")"
[ "$status" = 200 ] || fail "a Host header with a dot at its end returned $status"
status="$(curl -s -o /dev/null -w '%{http_code}' -H 'Host: docs.example.com..' "$BASE/docs/a.txt")"
[ "$status" = 404 ] || fail "a Host header with two dots at its end returned $status"
logged ' GET docs.example.com/docs/a.txt 200 ' || fail "the host in the access log"
logged ' GET docs.example.com/docs/a.txt%0A 404 ' || fail "the path in the access log"

echo "== a day that does not exist stops nothing while running"
document later-bad1 "host: $HOST" "path: /later-bad" "file: x.pdf" "updated: 2026-02-30"
document later-l4t3 "host: $HOST" "path: /later" "file: x.pdf"
printf '%%PDF-1.4\n%%%%EOF\n' > "$CONFIG/routes/later-l4t3/x.pdf"
chmod -R a+rX "$CONFIG/routes"
for _ in $(seq 1 50); do
  [ "$(code /later)" = 200 ] && break
  sleep 0.2
done
[ "$(code /later)" = 200 ] || fail "a document added after a broken one is not served: the reload stopped"
logged 'routes/later-bad1 is broken: route.yaml: not valid YAML' \
  || fail "the broken document is not reported"

echo "== restart loop is running"
# cloudflared exits only after Cloudflare's API has rejected the bogus token, so give it time
for _ in $(seq 1 60); do
  logged 'restarting in' && break
  sleep 0.5
done
logged 'restarting in' || fail "no restart line in the log after 30s"

echo "== stop"
docker stop -t 15 "$NAME" >/dev/null
EXIT="$(docker inspect -f '{{.State.ExitCode}}' "$NAME")"
[ "$EXIT" = 0 ] || fail "exit code $EXIT"
logged 'Stopped' || fail "no Stopped line"
grep -q '"catalogue-k3f9"' "$CONFIG/state/counters.json" || fail "counters not written by id"
logged 'Tunnel connected' && fail "connected with a bogus token?" || true
docker rm "$NAME" >/dev/null

echo "== without the connector: TUNNEL_MODE=external, no token; and a named time zone"
docker run -d --name "$NAME" $AS_ME \
  --read-only --tmpfs /tmp --cap-drop ALL --security-opt no-new-privileges:true \
  $MOUNTS -e TUNNEL_MODE=external -e TZ=Europe/Madrid -p 127.0.0.1::8080 \
  "$IMAGE" >/dev/null
PORT="$(docker port "$NAME" 8080 | head -1 | sed 's/.*://')"
BASE="http://127.0.0.1:$PORT"
for _ in $(seq 1 50); do
  [ "$(code /healthz)" = 200 ] && break
  sleep 0.2
done
[ "$(code /healthz)" = 200 ] || fail "healthz is not 200 in external mode"
[ "$(code /)" = 200 ] || fail "GET / in external mode"
docker exec "$NAME" pdftunnel healthcheck >/dev/null || fail "healthcheck fails in external mode"
logged 'TUNNEL_MODE=external' || fail "no external mode line"
# Madrid is one or two hours ahead of UTC. Without the time zone data in the image a named
# zone is read as UTC, and the log's times would be wrong without a word
case "$(docker exec "$NAME" date +%z)" in
  +0100 | +0200) ;;
  *) fail "TZ=Europe/Madrid is not read: the image has no time zone data" ;;
esac
docker stop -t 15 "$NAME" >/dev/null
EXIT="$(docker inspect -f '{{.State.ExitCode}}' "$NAME")"
[ "$EXIT" = 0 ] || fail "exit code $EXIT in external mode"

echo "== the panel: its own container, the same image"
# The hash is made in the image itself, through a pipe: scrypt works on Alpine
PASSWORD='smoke test password'
printf '%s\n' "$PASSWORD" | docker run --rm -i $AS_ME "$IMAGE" hash-password > "$WORK/panel_hash"
grep -Eq '^scrypt:n=65536,r=8,p=1:[A-Za-z0-9_-]{22}:[A-Za-z0-9_-]{43}$' "$WORK/panel_hash" \
  || { echo "FAIL: hash-password printed something else" >&2; exit 1; }
chmod a+r "$WORK/panel_hash"
# The panel's mounts: it writes the documents and its own folder, and only reads the rest
PANEL_MOUNTS="-v $CONFIG/config.yaml:/config/config.yaml:ro -v $CONFIG/site:/config/site:ro -v $CONFIG/routes:/config/routes -v $CONFIG/panel:/config/panel -v $CONFIG/state:/config/state:ro -v $WORK/panel_hash:/run/secrets/panel_password_hash:ro"
docker run -d --name "$PANEL_NAME" $AS_ME \
  --read-only --tmpfs /tmp --cap-drop ALL --security-opt no-new-privileges:true \
  $PANEL_MOUNTS -e FILE__PANEL_PASSWORD_HASH=/run/secrets/panel_password_hash \
  -e TRUSTED_PROXIES=10.0.0.0/8,172.16.0.0/12,192.168.0.0/16 \
  -p 127.0.0.1::8080 "$IMAGE" admin >/dev/null
PORT="$(docker port "$PANEL_NAME" 8080 | head -1 | sed 's/.*://')"
BASE="http://127.0.0.1:$PORT"
panel_fail() { echo "FAIL: $*" >&2; docker logs "$PANEL_NAME" >&2; exit 1; }
panel() { curl -s -H "Host: $PANEL_HOST" "$@"; }
for _ in $(seq 1 50); do
  [ "$(curl -s -o /dev/null -w '%{http_code}' "$BASE/healthz")" = 200 ] && break
  sleep 0.2
done
[ "$(curl -s -o /dev/null -w '%{http_code}' "$BASE/healthz")" = 200 ] || panel_fail "healthz is not 200"
docker exec "$PANEL_NAME" pdftunnel healthcheck >/dev/null || panel_fail "healthcheck fails for the panel"
status="$(curl -s -o /dev/null -w '%{http_code}' -H "Host: $HOST" "$BASE/login")"
[ "$status" = 404 ] || panel_fail "a wrong Host returned $status"
REDIRECT="$(panel -D - -o /dev/null "$BASE/")"
grep -qi '^HTTP/1.1 303' <<<"$REDIRECT" || panel_fail "a page without a session: $REDIRECT"
grep -qi '^location: /login' <<<"$REDIRECT" || panel_fail "the redirect does not lead to /login"
grep -qi '^cache-control: no-store' <<<"$REDIRECT" || panel_fail "no Cache-Control on the redirect"
status="$(panel -o /dev/null -w '%{http_code}' --data-urlencode 'password=not the password' "$BASE/login")"
[ "$status" = 403 ] || panel_fail "a wrong password returned $status"
# Behind a proxy that is trusted (here: Docker's own network, which the request comes through),
# the visitor's address is the last value of the header: the server library hands both on
status="$(panel -o /dev/null -w '%{http_code}' -H 'X-Forwarded-For: 198.51.100.1, 203.0.113.9' --data-urlencode 'password=still not it' "$BASE/login")"
[ "$status" = 403 ] || panel_fail "a wrong password through a proxy returned $status"
grep -q '"action": "login_failed", "address": "203.0.113.9"' "$CONFIG/panel/actions.log" \
  || panel_fail "the visitor's address is not read from the trusted proxy's header: $(cat "$CONFIG/panel/actions.log")"
# As a browser posts the form: with the panel's own origin. A browser sends `Origin: null`
# when the page's Referrer-Policy is no-referrer, and that is refused: so the value is checked
grep -qi '^referrer-policy: same-origin' <<<"$(panel -D - -o /dev/null "$BASE/login")" ||
  panel_fail "the sign-in page's Referrer-Policy is not same-origin"
status="$(panel -o /dev/null -w '%{http_code}' -H 'Origin: null' --data-urlencode "password=$PASSWORD" "$BASE/login")"
[ "$status" = 403 ] || panel_fail "a sign-in with Origin: null returned $status"
SIGNED="$(panel -D - -o /dev/null -H "Origin: http://$PANEL_HOST" --data-urlencode "password=$PASSWORD" "$BASE/login")"
grep -qi '^HTTP/1.1 303' <<<"$SIGNED" || panel_fail "the sign-in: $SIGNED"
COOKIE="$(grep -i '^set-cookie: __Host-pdftunnel=' <<<"$SIGNED" | sed 's/^[^:]*: //; s/;.*//')"
[ -n "$COOKIE" ] || panel_fail "no session cookie"
grep -qi 'Secure; HttpOnly; SameSite=Strict' <<<"$SIGNED" || panel_fail "the cookie's attributes"
panel -H "Cookie: $COOKIE" "$BASE/" | grep -q 'href="/d/catalogue-k3f9"' || panel_fail "the documents are not listed"
[ -s "$CONFIG/panel/secret.key" ] || panel_fail "no secret.key was made"
grep -q '"action": "login"' "$CONFIG/panel/actions.log" || panel_fail "the sign-in is not in the action log"

echo "== the panel writes, and the public container serves it"
# The public container again, next to the panel, with its own mounts: routes/ read-only
docker rm -f "$NAME" >/dev/null 2>&1 || true
docker run -d --name "$NAME" $AS_ME \
  --read-only --tmpfs /tmp --cap-drop ALL --security-opt no-new-privileges:true \
  $MOUNTS -e TUNNEL_MODE=external -e RELOAD_SECONDS=1 -e TZ=Europe/Madrid -p 127.0.0.1::8080 \
  "$IMAGE" >/dev/null
PUBLIC="http://127.0.0.1:$(docker port "$NAME" 8080 | head -1 | sed 's/.*://')"
public_code() { curl -s -o /dev/null -w '%{http_code}' -H "Host: $HOST" "$PUBLIC$1"; }
for _ in $(seq 1 50); do
  [ "$(public_code /healthz)" = 200 ] && break
  sleep 0.2
done

echo "== a timed document opens by itself: read-only documents, a named time zone, nothing written"
STARTS_ON="$(date -u -d '+6 seconds' +%Y-%m-%dT%H:%M:%SZ)"
document timed-t1m3 "host: $LIST" "path: /timed-guide" "file: t.pdf" "title: The timed guide" "listed: true" "starts_on: \"$STARTS_ON\""
printf '%%PDF-1.4\n%%%%EOF\n' > "$CONFIG/routes/timed-t1m3/t.pdf"
chmod -R a+rX "$CONFIG/routes/timed-t1m3"
BEFORE="$(cksum "$CONFIG/routes/timed-t1m3/route.yaml"; stat -c '%Y %Z' "$CONFIG/routes/timed-t1m3/route.yaml")"
list_code() { curl -s -o /dev/null -w '%{http_code}' -H "Host: $LIST" "$PUBLIC$1"; }
sleep 2.5  # two checks of the watcher: it has seen the document, and its time has not come
[ "$(list_code /timed-guide)" = 404 ] || fail "a timed document answers before its time ($STARTS_ON)"
curl -s -D - -o /dev/null -H "Host: $LIST" "$PUBLIC/timed-guide" | grep -qi '^cache-control: no-store' \
  || fail "the answer before its time may be kept by a cache"
curl -s -H "Host: $LIST" "$PUBLIC/" | grep -q 'The timed guide' && fail "a timed document is on the list page before its time"
logged 'routes/timed-t1m3 is not a document' && fail "the timed document was not read"
for _ in $(seq 1 60); do  # its time, and at most two seconds more
  [ "$(list_code /timed-guide)" = 200 ] && break
  sleep 0.2
done
[ "$(list_code /timed-guide)" = 200 ] || fail "a timed document did not open at its time ($STARTS_ON, now $(date -u +%H:%M:%S))"
[ "$(date -u +%s)" -ge "$(date -u -d "$STARTS_ON" +%s)" ] || fail "it opened before its time"
[ "$(date -u +%s)" -le "$(( $(date -u -d "$STARTS_ON" +%s) + 4 ))" ] || fail "it opened more than four seconds late"
curl -s -H "Host: $LIST" "$PUBLIC/" | grep -q 'The timed guide' || fail "a timed document is not on the list page at its time"
logged "routes/timed-t1m3 is switched on: its time has come (starts_on $STARTS_ON)" || fail "no line for the start"
[ "$BEFORE" = "$(cksum "$CONFIG/routes/timed-t1m3/route.yaml"; stat -c '%Y %Z' "$CONFIG/routes/timed-t1m3/route.yaml")" ] \
  || fail "the route.yaml of the timed document was touched"
STATUS_LINE="$(docker exec "$NAME" pdftunnel list | grep '^timed-t1m3')"
grep -q ' on ' <<<"$STATUS_LINE" || fail "list does not say the timed document is on: $STATUS_LINE"
TOKEN="$(panel -H "Cookie: $COOKIE" "$BASE/new" | grep -o 'name="csrf" value="[^"]*"' | head -1 | sed 's/.*value="//; s/"$//')"
[ -n "$TOKEN" ] || panel_fail "no csrf token on the upload form"
signed() { panel -H "Cookie: $COOKIE" "$@"; }
printf '%%PDF-1.4\nfirst\n%%%%EOF\n' > "$WORK/first.pdf"
printf '%%PDF-1.4\nsecond\n%%%%EOF\n' > "$WORK/second.pdf"
printf 'not a pdf\n' > "$WORK/fake.pdf"
UPLOADED="$(signed -D - -o /dev/null -F "csrf=$TOKEN" -F 'title=Smoke upload' -F "host=$HOST" \
  -F address=/smoke-upload -F enabled=1 -F "file=@$WORK/first.pdf" "$BASE/new")"
grep -qi '^HTTP/1.1 303' <<<"$UPLOADED" || panel_fail "the upload: $UPLOADED"
DOC="$(grep -i '^location:' <<<"$UPLOADED" | sed 's|.*/d/||; s/?.*//' | tr -d '\r')"
[ -d "$CONFIG/routes/$DOC" ] || panel_fail "no folder for the uploaded document ($DOC)"
for _ in $(seq 1 25); do  # within 5 seconds
  [ "$(public_code /smoke-upload)" = 200 ] && break
  sleep 0.2
done
[ "$(public_code /smoke-upload)" = 200 ] || panel_fail "the public container does not serve the upload within 5 seconds"
curl -s -H "Host: $HOST" "$PUBLIC/smoke-upload" | cmp -s - "$WORK/first.pdf" || panel_fail "the served upload differs"
status="$(signed -o /dev/null -w '%{http_code}' -F "csrf=$TOKEN" -F 'title=Fake' -F "host=$HOST" -F "file=@$WORK/fake.pdf" "$BASE/new")"
[ "$status" = 400 ] || panel_fail "a file that is not a PDF returned $status"
status="$(signed -o /dev/null -w '%{http_code}' -F "csrf=$TOKEN" -F "file=@$WORK/second.pdf" "$BASE/d/$DOC/file")"
[ "$status" = 303 ] || panel_fail "replacing the file returned $status"
curl -s -H "Host: $HOST" "$PUBLIC/smoke-upload" | cmp -s - "$WORK/second.pdf" || panel_fail "the replaced file is not served at once"
status="$(signed -o /dev/null -w '%{http_code}' -d "csrf=$TOKEN" "$BASE/d/$DOC/delete")"
[ "$status" = 303 ] || panel_fail "deleting returned $status"
for _ in $(seq 1 25); do
  [ "$(public_code /smoke-upload)" = 404 ] && break
  sleep 0.2
done
[ "$(public_code /smoke-upload)" = 404 ] || panel_fail "a deleted document is still served"
ENTRY="$(ls "$CONFIG/routes/.trash" | grep -- "-$DOC\$" | tail -1)"
[ -d "$CONFIG/routes/.trash/$ENTRY/document" ] || panel_fail "the deleted document is not in the trash"
status="$(signed -o /dev/null -w '%{http_code}' -d "csrf=$TOKEN" "$BASE/trash/$ENTRY/restore")"
[ "$status" = 303 ] || panel_fail "restoring returned $status"
for _ in $(seq 1 25); do
  [ "$(public_code /smoke-upload)" = 200 ] && break
  sleep 0.2
done
[ "$(public_code /smoke-upload)" = 200 ] || panel_fail "a restored document is not served"

echo "== a timed upload: the zone name a browser sends, known to the image"
# Chrome says Asia/Calcutta for India, a name of old that many systems no longer list. The
# image must know it, or a person there could not set a time at all
TOMORROW="$(date -u -d '+2 days' +%F)"
TIMED="$(signed -D - -o /dev/null -F "csrf=$TOKEN" -F 'title=Smoke timed' -F "host=$HOST" -F address=/smoke-timed \
  -F start_mode=timed -F "start_day=$TOMORROW" -F start_time=09:30 -F zone=Asia/Calcutta -F "file=@$WORK/first.pdf" "$BASE/new")"
grep -qi '^HTTP/1.1 303' <<<"$TIMED" || panel_fail "the timed upload: $TIMED"
TIMED_DOC="$(grep -i '^location:' <<<"$TIMED" | sed 's|.*/d/||; s/?.*//' | tr -d '\r')"
grep -q "^starts_on: '${TOMORROW}T04:00:00Z'\$" "$CONFIG/routes/$TIMED_DOC/route.yaml" \
  || panel_fail "09:30 in India is not 04:00 UTC: $(cat "$CONFIG/routes/$TIMED_DOC/route.yaml")"
sleep 2.5
[ "$(public_code /smoke-timed)" = 404 ] || panel_fail "a timed upload is served before its time"
signed "$BASE/d/$TIMED_DOC" | grep -q "<time datetime=\"${TOMORROW}T04:00:00Z\" data-local>" || panel_fail "the page does not carry the time"
status="$(signed -o /dev/null -w '%{http_code}' -F "csrf=$TOKEN" -F 'title=No zone' -F "host=$HOST" -F address=/smoke-no-zone \
  -F start_mode=timed -F "start_day=$TOMORROW" -F start_time=09:30 -F "file=@$WORK/first.pdf" "$BASE/new")"
[ "$status" = 400 ] || panel_fail "a time without a zone returned $status"
status="$(signed -o /dev/null -w '%{http_code}' -d "csrf=$TOKEN" "$BASE/d/$TIMED_DOC/enable")"
[ "$status" = 303 ] || panel_fail "switching a timed document on returned $status"
for _ in $(seq 1 25); do
  [ "$(public_code /smoke-timed)" = 200 ] && break
  sleep 0.2
done
[ "$(public_code /smoke-timed)" = 200 ] || panel_fail "a timed document that was switched on now is not served"
grep -q 'starts_on' "$CONFIG/routes/$TIMED_DOC/route.yaml" && panel_fail "the time stayed after it was switched on"
[ -z "$(ls -A "$CONFIG/routes/.incoming")" ] || panel_fail "something was left in routes/.incoming"
[ "$(stat -c '%a' "$CONFIG/routes/$DOC/route.yaml")" = 644 ] || panel_fail "the mode of route.yaml"
docker stop -t 15 "$NAME" >/dev/null
EXIT="$(docker inspect -f '{{.State.ExitCode}}' "$NAME")"
[ "$EXIT" = 0 ] || fail "the public container's exit code is $EXIT"
docker stop -t 15 "$PANEL_NAME" >/dev/null
EXIT="$(docker inspect -f '{{.State.ExitCode}}' "$PANEL_NAME")"
[ "$EXIT" = 0 ] || panel_fail "the panel's exit code is $EXIT"

echo "OK"
