#!/usr/bin/env bash
# Smoke test of a built image: start it the way the compose file does (read-only, no
# capabilities, unprivileged user, a mount for each folder) with a bogus tunnel token and a
# mapped port, fetch documents under their host names, check the headers and the endpoints,
# then stop it and expect a clean exit.
set -euo pipefail

IMAGE="${1:-pdftunnel:dev}"
NAME="pdftunnel-smoke-$$"
WORK="$(mktemp -d)"
trap 'docker rm -f "$NAME" >/dev/null 2>&1 || true; rm -rf "$WORK" 2>/dev/null || true' EXIT

HOST=docs.example.com
LIST=list.example.org    # has a list page
BARE=bare.example.net    # has neither a list page nor a document at /
CONFIG="$WORK/config"
mkdir -p "$CONFIG/routes" "$CONFIG/state" "$CONFIG/site"
cat > "$CONFIG/config.yaml" <<YAML
hosts:
  - $HOST
  - $LIST
  - $BARE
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
mkdir -p "$CONFIG/routes/docs-d0c5/files"
printf 'hello\n' > "$CONFIG/routes/docs-d0c5/files/a.txt"
document secret-x9y8 "host: $HOST" "path: /secret-k7f3q9x2" "file: s.pdf"
printf '%%PDF-1.4\n%%%%EOF\n' > "$CONFIG/routes/secret-x9y8/s.pdf"
document off-0ff1 "host: $HOST" "path: /off" "file: o.pdf" "listed: true" "enabled: false"
printf '%%PDF-1.4\n%%%%EOF\n' > "$CONFIG/routes/off-0ff1/o.pdf"
document listed-l1s7 "host: $LIST" "path: /listed-guide" "file: l.pdf" "title: The listed guide" "listed: true"
printf '%%PDF-1.4\n%%%%EOF\n' > "$CONFIG/routes/listed-l1s7/l.pdf"
document hidden-h1d3 "host: $LIST" "path: /hidden-guide" "file: h.pdf" "title: The hidden guide"
printf '%%PDF-1.4\n%%%%EOF\n' > "$CONFIG/routes/hidden-h1d3/h.pdf"
chmod -R a+rwX "$CONFIG"
# Every run as the caller's own user, the way the compose file's `user:` override does, so
# what the container writes (state/) is owned by the caller and can be cleaned up
AS_ME="--user $(id -u):$(id -g)"
# The public container's mounts: it reads the settings and the documents, and writes its state
MOUNTS="-v $CONFIG/config.yaml:/config/config.yaml:ro -v $CONFIG/site:/config/site:ro -v $CONFIG/routes:/config/routes:ro -v $CONFIG/state:/config/state"

echo "== --version, check-config, token"
docker run --rm $AS_ME "$IMAGE" --version
docker run --rm $AS_ME $MOUNTS "$IMAGE" check-config
docker run --rm $AS_ME "$IMAGE" token | grep -Eq '^[a-z0-9]{22}$'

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
for path in /old.pdf /catalogue.pdf /route.yaml /catalogue-k3f9/catalogue.pdf /docs/../old.pdf /off /nope; do
  status="$(code "$path")"
  [ "$status" = 404 ] || fail "$path returned $status"
done
status="$(curl -s -o /dev/null -w '%{http_code}' -H 'Host: nope.example.com' "$BASE/")"
[ "$status" = 404 ] || fail "a host name that is not in hosts: returned $status"
not_found="$(get -D - -o /dev/null "$BASE/nope")"
grep -qi '^cache-control: no-store' <<<"$not_found" || fail "no Cache-Control on not found"
status="$(get -o /dev/null -w '%{http_code}' -X POST "$BASE/")"
[ "$status" = 405 ] || fail "POST returned $status"

echo "== list pages and the pictures of site/"
PAGE="$(curl -s -H "Host: $LIST" "$BASE/")"
grep -q '<h1>Smoke guides</h1>' <<<"$PAGE" || fail "no list page under $LIST: $PAGE"
grep -q 'The listed guide' <<<"$PAGE" || fail "the listed document is not on the page"
grep -q 'The hidden guide' <<<"$PAGE" && fail "an unlisted document is on the page"
grep -q 'src="/_pdftunnel/site/logo.png"' <<<"$PAGE" || fail "the logo is not on the page"
status="$(curl -s -o /dev/null -w '%{http_code}' -H "Host: $BARE" "$BASE/")"
[ "$status" = 404 ] || fail "a host name without a block answered / with $status"
[ "$(code /_pdftunnel/site/logo.png)" = 200 ] || fail "a picture of site/ is not served"
[ "$(code /_pdftunnel/site/pages.yaml)" = 404 ] || fail "pages.yaml is served"
docker logs "$NAME" 2>&1 | grep -q 'List pages: 1 working, 0 broken' || fail "no List pages line"

echo "== listing, health, status"
get "$BASE/docs/" | grep -q 'href="/docs/a.txt"' || fail "listing"
[ "$(code /healthz)" = 503 ] || fail "healthz should be 503 with a bogus token"
[ "$(code /api/status)" = 401 ] || fail "status without token"
STATUS="$(get -H 'Authorization: Bearer smoke' "$BASE/api/status")"
grep -q '"state": *"\(down\|connecting\)"' <<<"$STATUS" || fail "tunnel state: $STATUS"
grep -q '"id": *"catalogue-k3f9"' <<<"$STATUS" || fail "documents in status"
docker exec "$NAME" pdftunnel healthcheck && fail "healthcheck should fail" || true

echo "== restart loop is running"
# cloudflared exits only after Cloudflare's API has rejected the bogus token, so give it time
for _ in $(seq 1 60); do
  docker logs "$NAME" 2>&1 | grep -q 'restarting in' && break
  sleep 0.5
done
docker logs "$NAME" 2>&1 | grep -q 'restarting in' || fail "no restart line in the log after 30s"

echo "== stop"
docker stop -t 15 "$NAME" >/dev/null
EXIT="$(docker inspect -f '{{.State.ExitCode}}' "$NAME")"
[ "$EXIT" = 0 ] || fail "exit code $EXIT"
docker logs "$NAME" 2>&1 | grep -q 'Stopped' || fail "no Stopped line"
grep -q '"catalogue-k3f9"' "$CONFIG/state/counters.json" || fail "counters not written by id"
grep -q 'Tunnel connected' <(docker logs "$NAME" 2>&1) && fail "connected with a bogus token?" || true
docker rm "$NAME" >/dev/null

echo "== without the connector: TUNNEL_MODE=external, no token"
docker run -d --name "$NAME" $AS_ME \
  --read-only --tmpfs /tmp --cap-drop ALL --security-opt no-new-privileges:true \
  $MOUNTS -e TUNNEL_MODE=external -p 127.0.0.1::8080 \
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
docker logs "$NAME" 2>&1 | grep -q 'TUNNEL_MODE=external' || fail "no external mode line"
docker stop -t 15 "$NAME" >/dev/null
EXIT="$(docker inspect -f '{{.State.ExitCode}}' "$NAME")"
[ "$EXIT" = 0 ] || fail "exit code $EXIT in external mode"

echo "OK"
