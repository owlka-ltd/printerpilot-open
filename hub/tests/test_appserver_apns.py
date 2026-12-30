"""``appserver.apns``: the ONE copy of the APNs rules PrinterPilot's hub and another app share.

Every test names the mutation that turns it red. Nothing here touches the network or the Keychain: keys are generated.
"""
import base64
import json
import subprocess
import sys
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

from appserver import API_VERSION, apns

HUB = Path(__file__).resolve().parents[1]


def _pem(key) -> str:
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption()).decode()


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def test_the_provider_token_verifies_against_the_key_and_carries_kid_iss_iat():
    """MUTATION: sign DER instead of raw r||s, or drop ``kid`` -> red."""
    key = ec.generate_private_key(ec.SECP256R1())
    tok = apns.sign_provider_token("KID123", "TEAM45", _pem(key), now=1_700_000_000)
    head, claims, sig = tok.split(".")
    assert json.loads(_unb64(head)) == {"alg": "ES256", "kid": "KID123"}
    assert json.loads(_unb64(claims)) == {"iss": "TEAM45", "iat": 1_700_000_000}
    raw = _unb64(sig)
    assert len(raw) == 64
    der = encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big"))
    key.public_key().verify(der, f"{head}.{claims}".encode(), ec.ECDSA(hashes.SHA256()))


def test_a_wrong_key_is_refused_without_quoting_it():
    """MUTATION: accept an RSA key -> no error, red; put the PEM in the message -> red."""
    rsa_pem = _pem(rsa.generate_private_key(public_exponent=65537, key_size=2048))
    with pytest.raises(apns.ApnsKeyError) as e:
        apns.sign_provider_token("K", "T", rsa_pem)
    assert "EC P-256" in str(e.value) and "BEGIN" not in str(e.value)
    with pytest.raises(apns.ApnsKeyError) as e:
        apns.sign_provider_token("K", "T", "-----BEGIN PRIVATE KEY-----\nnot a key\n-----END PRIVATE KEY-----\n")
    assert "not a key" not in str(e.value)


def test_the_cache_re_signs_only_when_the_token_is_old():
    """MUTATION: never re-sign -> the same token after the lifetime, red."""
    pem = _pem(ec.generate_private_key(ec.SECP256R1()))
    c = apns.TokenCache(lifetime=100)
    a = c.get("K", "T", pem, now=1000)
    assert c.get("K", "T", pem, now=1099) == a
    assert c.get("K", "T", pem, now=1101) != a


def test_only_unregistered_prunes_a_token_bad_device_token_never_does():
    """Owlka's rule (the relay push.rs, R2-N23): BadDeviceToken is also the wrong-environment answer, so pruning on it
    deletes good phones. MUTATION: return UNREGISTERED for BadDeviceToken -> red."""
    assert apns.token_fate(410, "Unregistered") == apns.UNREGISTERED
    assert apns.token_fate(400, "Unregistered") == apns.UNREGISTERED
    assert apns.token_fate(400, "BadDeviceToken") == apns.BAD_TOKEN
    assert apns.token_fate(400, "DeviceTokenNotForTopic") == apns.KEEP
    assert apns.token_fate(429, "TooManyRequests") == apns.KEEP


def test_the_host_is_the_one_the_phone_stated():
    """MUTATION: ignore the stated environment -> a Debug phone's token goes to production, red."""
    assert apns.host_for("sandbox") == apns.SANDBOX_HOST
    assert apns.host_for("production") == apns.PROD_HOST
    assert apns.host_for(None) == apns.PROD_HOST
    assert apns.host_for("weird", default=apns.SANDBOX_HOST) == apns.SANDBOX_HOST


def test_a_callers_data_can_never_replace_the_alert():
    """MUTATION: spread ``data`` after ``aps`` -> the alert is replaced and the push arrives empty, red."""
    p = apns.alert_payload("T", "B", interruption_level="time-sensitive", badge=-3, category="CARD",
                           data={"aps": {"x": 1}, "link": "app://x"})
    assert p["aps"]["alert"] == {"title": "T", "body": "B"}
    assert p["aps"]["interruption-level"] == "time-sensitive" and p["aps"]["badge"] == 0
    assert p["aps"]["category"] == "CARD" and p["link"] == "app://x"
    with pytest.raises(ValueError):
        apns.alert_payload("T", "B", interruption_level="urgent")
    assert "interruption-level" not in apns.alert_payload("T", "B")["aps"]


def test_the_collapse_id_is_cut_by_bytes_and_the_reason_is_parsed():
    """MUTATION: cut by characters -> 70 bytes, red."""
    h = apns.headers("JWT", "com.x", collapse_id="é" * 40)
    assert len(h["apns-collapse-id"].encode()) <= 64 and h["authorization"] == "bearer JWT"
    assert apns.parse_reason('{"reason":"BadDeviceToken"}') == "BadDeviceToken"
    assert apns.parse_reason("upstream exploded") == "upstream exploded"


def test_api_version_and_a_light_import():
    """Another app's nightly job imports this under Homebrew python (no aiohttp). MUTATION: import cryptography at
    module level -> still fine there, but import httpx or aiohttp -> red."""
    assert API_VERSION >= 1
    r = subprocess.run([sys.executable, "-c", "import sys; import appserver.apns; "
                        "assert not {'aiohttp', 'httpx', 'cryptography'} & set(sys.modules), sorted(sys.modules)"],
                       cwd=str(HUB), capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr[-500:]


def test_no_other_hub_module_signs_its_own_apns_token():
    """GUARD: the ES256 provider token is signed in ONE place. MUTATION: paste the old signing back into push.py -> red."""
    found = [f.relative_to(HUB).as_posix() for root in ("printerpilot_hub", "claude_tab")
             for f in (HUB / root).rglob("*.py")
             if "decode_dss_signature" in f.read_text(encoding="utf-8") or '"ES256"' in f.read_text(encoding="utf-8")]
    assert found == [], f"sign APNs tokens with appserver.apns, not here: {found}"
