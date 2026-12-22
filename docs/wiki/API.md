# API

One endpoint for dashboards, and a health check for Docker. Both are reachable through the
tunnel under every host name, so the status endpoint is authenticated.

## GET /healthz

`200 ok` while the tunnel has at least one registered connection; `503 tunnel <state>`
otherwise, where the state is `starting`, `connecting`, `down` (cloudflared exited and a
restart is scheduled) or `stopped`. With `TUNNEL_MODE=external` there is no tunnel here, and
the answer is `200 ok` while the web server answers. Docker's `HEALTHCHECK` calls it every 30
seconds. The panel has the same address, and it always answers `200 ok`.

## GET /api/status

Needs `Authorization: Bearer <API_TOKEN>`, or a valid Cloudflare Access login when the
`access:` section is configured and the Access application covers `/api`. `404` when neither
is configured, `401` when the credential is missing or wrong.

```bash
curl -H "Authorization: Bearer $API_TOKEN" https://docs.example.com/api/status
```

```json
{
  "version": "2.0",
  "tunnel": {
    "mode": "builtin",
    "cloudflared_version": "2026.10.7",
    "state": "connected",
    "connections": 2,
    "restarts": 0,
    "last_exit_code": null,
    "last_error": null,
    "connected_since": "2026-11-03T09:41:06+00:00"
  },
  "config": {
    "hosts": ["docs.example.com"],
    "documents": 3,
    "broken": 1,
    "pages": [],
    "access_configured": false,
    "error": null
  },
  "documents": [
    {
      "id": "catalogue-k3f9",
      "host": "docs.example.com",
      "path": "/",
      "kind": "file",
      "enabled": true,
      "starts_on": null,
      "listed": true,
      "access": false,
      "exists": true,
      "size": 32208295,
      "modified": "2026-04-20T16:12:46+00:00",
      "requests": 1284,
      "error": null
    },
    {
      "id": "docs-d0c5",
      "host": "docs.example.com",
      "path": "/docs/",
      "kind": "dir",
      "enabled": true,
      "starts_on": null,
      "listed": true,
      "access": false,
      "exists": true,
      "size": null,
      "modified": null,
      "requests": 57,
      "error": null,
      "files": 3
    },
    {
      "id": "price-list-x2b7",
      "host": null,
      "path": null,
      "kind": null,
      "enabled": null,
      "starts_on": null,
      "listed": null,
      "access": null,
      "exists": null,
      "size": null,
      "modified": null,
      "requests": 12,
      "error": "route.yaml: not valid YAML: ..."
    }
  ]
}
```

- `starts_on` (since 2.3) is the moment a document opens by itself, or `null`. Until that
  moment the document is "not found" although `enabled` is `true`.
- `tunnel.restarts` counts cloudflared restarts since the container started;
  `last_exit_code` and `last_error` describe the latest exit. With `TUNNEL_MODE=external`,
  `mode` and `state` are both `external` and the other fields of `tunnel` are `null`.
- `config.error` is the problem with the latest edit of `config.yaml` while the previous
  configuration is in use, `null` when the file is fine. `config.documents` counts every
  document folder, the broken ones included; `config.broken` counts those. `config.pages` lists
  the host names with a working list page.
- `documents[].requests` is the number of opens, kept across restarts: requests for the whole
  file that reached pdftunnel. With Cloudflare's cache on, repeated views within
  `cache.max_age` are answered by Cloudflare and are not counted.
- `exists` is `false` when the file or folder is missing; `size` and `modified` are then
  `null`. A folder document has `files`, the number of files the listing of its own address
  shows (the folders inside it are not counted), and its
  `size` and `modified` are `null`.
- `error` is the problem of a broken document. When its `route.yaml` could not be read at all,
  only `id`, `requests` and `error` are known; the other fields are `null`.

The endpoint answers `GET` and `HEAD`, under any host name. Answers carry
`Cache-Control: no-store`.

**From 1.x:** the payload changed. `routes` became `documents`, a document is found by its
`id`, `target` is gone, and `config` has `hosts`, `documents`, `broken` and `pages` in place of
`routes` and `index`. A dashboard that reads `routes[0].requests` must read
`documents[0].requests`, or better the document with a given `id`.

## Widgets

**Homepage** (`services.yaml`), the Custom API widget:

```yaml
- Catalogue:
    icon: mdi-file-pdf-box
    href: https://docs.example.com/
    widget:
      type: customapi
      url: https://docs.example.com/api/status
      headers:
        Authorization: Bearer {{HOMEPAGE_VAR_PDFTUNNEL_TOKEN}}
      mappings:
        - field: tunnel.state
          label: Tunnel
        - field:
            documents:
              0: requests
          label: Opens
          format: number
```

**Home Assistant** (`configuration.yaml`), a REST sensor:

```yaml
rest:
  - resource: https://docs.example.com/api/status
    headers:
      Authorization: !secret pdftunnel_bearer
    scan_interval: 300
    sensor:
      - name: Catalogue opens
        value_template: >-
          {{ (value_json.documents | selectattr('id', 'eq', 'catalogue-k3f9')
              | first).requests }}
      - name: Catalogue tunnel
        value_template: "{{ value_json.tunnel.state }}"
```
