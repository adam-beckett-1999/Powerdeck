from typing import Annotated

from fastapi import Depends, FastAPI
from starlette.middleware.base import RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response

from app.auth.router import get_current_user, router as auth_router
from app.drivers.base import Device, DeviceDriver
from app.drivers.simulator import SimulatedDriver
from app.models import User

app = FastAPI(title="Powerdeck", version="0.1.0")
simulator: DeviceDriver = SimulatedDriver()
app.include_router(auth_router)


@app.middleware("http")
async def security_headers(
    request: Request,
    call_next: RequestResponseEndpoint,
) -> Response:
    response = await call_next(request)
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
    return response


@app.get("/api/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/simulator/devices", response_model=list[Device])
async def simulated_devices(_: Annotated[User, Depends(get_current_user)]) -> list[Device]:
    return await simulator.list_devices()
