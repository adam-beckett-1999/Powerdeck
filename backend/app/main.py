from fastapi import FastAPI

from app.drivers.base import Device, DeviceDriver
from app.drivers.simulator import SimulatedDriver

app = FastAPI(title="Powerdeck", version="0.1.0")
simulator: DeviceDriver = SimulatedDriver()


@app.get("/api/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/simulator/devices", response_model=list[Device])
async def simulated_devices() -> list[Device]:
    return await simulator.list_devices()
