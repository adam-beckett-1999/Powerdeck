from dataclasses import dataclass
from typing import Literal, Protocol


@dataclass(frozen=True)
class Device:
    id: str
    name: str
    kind: Literal["ups", "pdu"]
    manufacturer: str
    model: str


class DeviceDriver(Protocol):
    async def list_devices(self) -> list[Device]: ...
