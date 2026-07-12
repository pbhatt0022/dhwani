import pathlib
import sys

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from pc_orchestrator import api_server  # noqa: E402


@pytest.fixture(scope="module")
def client():
    with TestClient(api_server.app) as c:
        yield c


def test_qr_endpoint_returns_svg_without_crashing(client):
    response = client.get("/qr", params={"text": "http://example.test"})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("image/svg+xml")
