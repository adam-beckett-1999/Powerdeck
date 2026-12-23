from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.middleware.base import RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response

from app.auth.router import get_current_user, router as auth_router
from app.auth.oidc import router as oidc_router
from app.database import SessionLocal
from app.devices import router as devices_router
from app.drivers.base import Device, DeviceDriver
from app.drivers.simulator import SimulatedDriver
from app.models import User
from app.proxy import ForwardedHeadersMiddleware, configured_proxies, router as proxy_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    with SessionLocal() as db:
        _, app.state.trusted_proxies = configured_proxies(db)
    yield


app = FastAPI(title="RackFuse", version="0.1.0", lifespan=lifespan)
app.add_middleware(ForwardedHeadersMiddleware)
simulator: DeviceDriver = SimulatedDriver()
app.include_router(auth_router)
app.include_router(oidc_router)
app.include_router(devices_router)
app.include_router(proxy_router)


@app.exception_handler(RequestValidationError)
async def validation_error(_request: Request, _exc: RequestValidationError) -> JSONResponse:
    return JSONResponse(status_code=422, content={"detail": "Invalid request"})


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
