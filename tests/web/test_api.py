from tests.conftest import HOST, OTHER, write_document
from tests.fakes.access import FakeKeys


async def test_off_without_token_or_access(client, deps):
    deps.api_token = None
    deps.source.verifier = None
    response = await client.get("/api/status")
    assert response.status_code == 404 and response.headers["cache-control"] == "no-store"


async def test_unauthorised(client, deps):
    deps.api_token = "right"
    response = await client.get("/api/status")
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert response.headers["cache-control"] == "no-store"
    assert (
        await client.get("/api/status", headers={"Authorization": "Bearer wrong"})
    ).status_code == 401
    assert (
        await client.get("/api/status", headers={"Authorization": "Basic cmlnaHQ="})
    ).status_code == 401


async def test_answers_under_any_host(client, deps):
    deps.api_token = "t"
    response = await client.get(
        "/api/status", headers={"Authorization": "Bearer t", "Host": "nope.example.net"}
    )
    assert response.status_code == 200


async def test_status_with_bearer(client, deps, paths):
    deps.api_token = "right"
    write_document(paths, "broken-b4d1", "host: [")
    deps.source.reconfigure()
    await client.get("/")
    response = await client.get("/api/status", headers={"Authorization": "Bearer right"})
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["version"] == "test"
    assert body["tunnel"]["mode"] == "builtin"
    assert body["tunnel"]["state"] == "connected" and body["tunnel"]["connections"] == 2
    assert body["tunnel"]["cloudflared_version"] == "2026.10.7"
    assert body["tunnel"]["connected_since"] == "2026-01-01T00:00:00+00:00"
    total = len(body["documents"])
    assert body["config"] == {
        "hosts": [HOST, OTHER],
        "documents": total,
        "broken": 1,
        "pages": [],
        "access_configured": True,
        "error": None,
    }
    documents = {d["id"]: d for d in body["documents"]}
    root = documents["catalogue-k3f9"]
    assert root["modified"].endswith("+00:00") and root["size"] > 0
    assert root == {
        "id": "catalogue-k3f9",
        "host": HOST,
        "path": "/",
        "kind": "file",
        "enabled": True,
        "starts_on": None,
        "listed": True,
        "access": False,
        "exists": True,
        "size": root["size"],
        "modified": root["modified"],
        "requests": 1,
        "error": None,
    }
    missing = documents["missing-m1ss"]
    assert missing["exists"] is False and missing["error"] is None
    assert missing["size"] is None and missing["modified"] is None
    docs = documents["docs-d0c5"]
    assert docs["kind"] == "dir" and docs["exists"] and docs["files"] == 3
    assert docs["size"] is None and docs["modified"] is None
    assert documents["private-pr1v"]["access"] is True
    assert documents["secret-x9y8"]["listed"] is False
    assert documents["off-0ff1"]["enabled"] is False
    broken = documents["broken-b4d1"]
    assert broken["error"].startswith("route.yaml: not valid YAML")
    assert broken["host"] is None and broken["kind"] is None and broken["exists"] is None


async def test_status_with_access_login(client, deps, keys, caplog):
    deps.api_token = None
    ok = await client.get("/api/status", headers={"Cf-Access-Jwt-Assertion": keys.token()})
    assert ok.status_code == 200
    bad = await client.get("/api/status", headers={"Cf-Access-Jwt-Assertion": FakeKeys().token()})
    assert bad.status_code == 401
    assert "Status API refused" in caplog.text
    assert (await client.get("/api/status")).status_code == 401


async def test_status_reports_config_error_and_missing_folder(client, deps, paths):
    deps.api_token = "t"
    deps.source.config_error = "config.yaml: hosts[0]: must be a host name"
    write_document(paths, "nodir-n0d1", {"host": HOST, "path": "/x/", "dir": "files"})
    deps.source.reconfigure()
    body = (await client.get("/api/status", headers={"Authorization": "Bearer t"})).json()
    assert body["config"]["error"].endswith("must be a host name")
    entry = next(d for d in body["documents"] if d["id"] == "nodir-n0d1")
    assert entry["exists"] is False and entry["files"] == 0 and entry["error"] is None


async def test_a_file_gone_between_the_check_and_the_answer(client, deps, paths, monkeypatch):
    deps.api_token = "t"
    monkeypatch.setattr(
        deps.source.routes, "file_for", lambda entry: paths.routes_dir / "vanished.pdf"
    )
    response = await client.get("/api/status", headers={"Authorization": "Bearer t"})
    assert response.status_code == 200
    document = next(d for d in response.json()["documents"] if d["id"] == "catalogue-k3f9")
    assert document["exists"] is False and document["size"] is None
    assert document["modified"] is None and document["error"] is None
