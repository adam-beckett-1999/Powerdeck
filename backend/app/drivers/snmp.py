import asyncio
import re

from pysnmp.hlapi.v1arch.asyncio import (
    CommunityData,
    SnmpDispatcher,
    UdpTransportTarget,
    get_cmd,
)
from pysnmp.error import PySnmpError

SYS_DESCR_OID = "1.3.6.1.2.1.1.1.0"
SYS_OBJECT_ID_OID = "1.3.6.1.2.1.1.2.0"


class SnmpConnectionError(RuntimeError):
    pass


def _safe_value(value: object, max_length: int) -> str:
    rendered = str(value)
    return "".join(character for character in rendered if character.isprintable())[:max_length]


async def identify_device(
    host: str,
    port: int,
    version: str,
    community: str,
) -> tuple[str, str]:
    dispatcher = SnmpDispatcher()
    try:
        try:
            target = await asyncio.wait_for(
                UdpTransportTarget.create(
                    (host, port),
                    timeout=2,
                    retries=0,
                ),
                timeout=3,
            )
        except TimeoutError as exc:
            raise SnmpConnectionError("SNMP target resolution timed out") from exc
        except (OSError, PySnmpError, ValueError) as exc:
            raise SnmpConnectionError("Unable to resolve the SNMP endpoint") from exc
        try:
            error, error_status, _error_index, bindings = await asyncio.wait_for(
                get_cmd(
                    dispatcher,
                    CommunityData(community, mpModel=0 if version == "v1" else 1),
                    target,
                    (SYS_DESCR_OID, None),
                    (SYS_OBJECT_ID_OID, None),
                ),
                timeout=3,
            )
        except TimeoutError as exc:
            raise SnmpConnectionError("No SNMP response received before timeout") from exc
        except OSError as exc:
            raise SnmpConnectionError("Unable to reach the SNMP endpoint") from exc
        except PySnmpError as exc:
            raise SnmpConnectionError("SNMP request failed") from exc
        if error is not None:
            raise SnmpConnectionError("No SNMP response received")
        if error_status:
            raise SnmpConnectionError("The device rejected the read-only SNMP request")
        if len(bindings) != 2:
            raise SnmpConnectionError("The device returned an incomplete SNMP response")
        description = _safe_value(bindings[0][1], 512)
        object_id = _safe_value(bindings[1][1], 256)
        if not description or not object_id or re.fullmatch(r"[0-9.]+", object_id) is None:
            raise SnmpConnectionError("The device returned invalid SNMP identity values")
        return description, object_id
    finally:
        dispatcher.close()
