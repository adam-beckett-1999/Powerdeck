from app.drivers.base import Device


class SimulatedDriver:
    async def list_devices(self) -> list[Device]:
        return [
            Device("sim-ups-1", "Example UPS", "ups", "Simulated", "Virtual UPS"),
            Device("sim-pdu-1", "Example PDU", "pdu", "Simulated", "Virtual PDU"),
        ]
