from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_health():
    assert client.get("/api/health").json() == {"status": "ok"}


def test_simulated_inventory_is_read_only_and_labelled():
    response = client.get("/api/simulator/devices")
    assert response.status_code == 200
    devices = response.json()
    assert {device["kind"] for device in devices} == {"ups", "pdu"}
    assert all(device["manufacturer"] == "Simulated" for device in devices)
    assert client.post("/api/simulator/devices").status_code == 405
