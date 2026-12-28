from pydantic import SecretStr

from relayflow.core.signatures import SigningKeys, signature, verify_signature

MASTER = SecretStr("test-master-key-01234567890123456789")


def test_derived_endpoint_keys_are_stable_and_separate() -> None:
    keys = SigningKeys(MASTER)
    salt, first, _ = keys.create("ep_a")
    assert keys.derive("ep_a", salt) == first
    assert keys.derive("ep_b", salt) != first
    second_salt, second, _ = keys.create("ep_a")
    assert second_salt != salt
    assert second != first


def test_signature_uses_timestamp_and_exact_body() -> None:
    key = bytes(range(32))
    raw = b'{"order":7}'
    signed = signature("1700000000", raw, key)
    assert verify_signature("1700000000", raw, key, signed, now=1700000001)
    assert not verify_signature("1700000000", raw + b" ", key, signed, now=1700000001)
    assert not verify_signature("1700000000", raw, key, signed, now=1700000400)
    assert not verify_signature("1700000000", raw, key, signed, now=1699999600)
    assert not verify_signature("bad", raw, key, signed, now=1700000000)
    assert not verify_signature(
        "1700000000", raw, key, "v1=" + "0" * 64, now=1700000000
    )


def test_key_not_present_in_endpoint_model() -> None:
    keys = SigningKeys(MASTER)
    salt, raw, presented = keys.create("ep_a")
    assert presented.startswith("whsec_")
    assert len(raw) == 32
    assert len(salt) == 64
    assert raw.hex() not in salt
