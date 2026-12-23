import pytest

from app.device_secrets import DeviceSecretError, decrypt_community, encrypt_community
from app.drivers import snmp


@pytest.mark.parametrize(("version", "mp_model"), [("v1", 0), ("v2c", 1)])
@pytest.mark.anyio
async def test_identify_device_uses_single_read_only_standard_mib_get(
    monkeypatch, version, mp_model
):
    class Dispatcher:
        closed = False

        def close(self):
            self.closed = True

    dispatcher = Dispatcher()
    monkeypatch.setattr(snmp, "SnmpDispatcher", lambda: dispatcher)

    class Target:
        @staticmethod
        async def create(address, **kwargs):
            assert address == ("192.0.2.10", 161)
            assert kwargs == {"timeout": 2, "retries": 0}
            return object()

    monkeypatch.setattr(snmp, "UdpTransportTarget", Target)

    async def get_cmd(actual_dispatcher, community, _target, *bindings):
        assert actual_dispatcher is dispatcher
        assert community.communityName == "read-only"
        assert community.mpModel == mp_model
        assert bindings == (
            (snmp.SYS_DESCR_OID, None),
            (snmp.SYS_OBJECT_ID_OID, None),
        )
        return None, 0, 0, (
            (snmp.SYS_DESCR_OID, "Test UPS"),
            (snmp.SYS_OBJECT_ID_OID, "1.3.6.1.2.1"),
        )

    monkeypatch.setattr(snmp, "get_cmd", get_cmd)
    assert await snmp.identify_device("192.0.2.10", 161, version, "read-only") == (
        "Test UPS",
        "1.3.6.1.2.1",
    )
    assert dispatcher.closed


@pytest.mark.anyio
async def test_identify_device_rejects_invalid_identity_and_closes_dispatcher(monkeypatch):
    class Dispatcher:
        closed = False

        def close(self):
            self.closed = True

    dispatcher = Dispatcher()
    monkeypatch.setattr(snmp, "SnmpDispatcher", lambda: dispatcher)

    class Target:
        @staticmethod
        async def create(_address, **_kwargs):
            return object()

    monkeypatch.setattr(snmp, "UdpTransportTarget", Target)

    async def get_cmd(*_args):
        return None, 0, 0, (
            (snmp.SYS_DESCR_OID, "Example"),
            (snmp.SYS_OBJECT_ID_OID, "not-an-object-id"),
        )

    monkeypatch.setattr(snmp, "get_cmd", get_cmd)
    with pytest.raises(snmp.SnmpConnectionError, match="invalid SNMP identity"):
        await snmp.identify_device("192.0.2.10", 161, "v2c", "read-only")
    assert dispatcher.closed


def test_device_community_is_encrypted_and_requires_the_correct_key(monkeypatch):
    from cryptography.fernet import Fernet

    key = Fernet.generate_key().decode()
    monkeypatch.setenv("DEVICE_ENCRYPTION_KEY", key)
    encrypted = encrypt_community("sensitive community")
    assert encrypted != "sensitive community"
    assert decrypt_community(encrypted) == "sensitive community"
    monkeypatch.setenv("DEVICE_ENCRYPTION_KEY", Fernet.generate_key().decode())
    with pytest.raises(DeviceSecretError, match="Unable to decrypt"):
        decrypt_community(encrypted)
