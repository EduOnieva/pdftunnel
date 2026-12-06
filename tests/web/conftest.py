from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

from pdftunnel.access import AccessVerifier
from pdftunnel.config.schema import AccessConfig, Config
from pdftunnel.serve import Counters
from pdftunnel.web import create_app
from tests.conftest import HOST, OTHER
from tests.fakes.access import AUD, TEAM, FakeKeys
from tests.fakes.sources import FakeDeps, FakeSource, FakeTunnel


def make_config(**overrides: Any) -> Config:
    base: dict[str, Any] = {
        "hosts": [HOST, OTHER],
        "access": AccessConfig(team_domain=TEAM, audience=AUD),
    }
    base.update(overrides)
    return Config(**base)


@pytest.fixture
def keys() -> FakeKeys:
    return FakeKeys()


@pytest.fixture
def deps(paths, keys, tmp_path) -> FakeDeps:
    config = make_config()
    verifier = AccessVerifier(config.access, keys=keys)
    return FakeDeps(
        source=FakeSource(paths, config, verifier),
        tunnel=FakeTunnel(),
        counters=Counters(tmp_path / "counters.json"),
    )


@pytest.fixture
async def client(deps) -> AsyncIterator[httpx.AsyncClient]:
    """A client whose requests carry `Host: docs.example.com`."""
    transport = httpx.ASGITransport(app=create_app(deps))
    async with httpx.AsyncClient(transport=transport, base_url=f"http://{HOST}") as client:
        yield client
