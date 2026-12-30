"""The hub's half of the key fingerprint the customer compares at pairing.

THE VECTORS IN THIS FILE ARE THE CONTRACT. `PrinterPilotTests/HubKeyFingerprintTests.swift` asserts
the SAME inputs give the SAME ten characters. Two implementations that agree only with themselves
would show a customer two different codes for one hub, which teaches them a mismatch is normal, which
is worse than having no fingerprint at all. `RelayCrypto` is pinned the same way and for the same
reason.
"""
import base64

from printerpilot_hub import hub_key_fingerprint as fp
from printerpilot_hub import relay_pair_code as rpc

# Two fixed 32-byte keys, chosen so the bytes are obvious and a transcription error in either
# implementation is visible rather than subtle.
ROUTING = base64.b64encode(bytes(range(32))).decode()                      # 00 01 02 ... 1f
BOX = base64.b64encode(bytes(range(32, 64))).decode()                      # 20 21 22 ... 3f
ZEROS = base64.b64encode(bytes(32)).decode()
ONES = base64.b64encode(b"\xff" * 32).decode()

# Produced by THIS implementation and copied into the Swift test. If a change here moves them, the
# Swift test must move in the same commit or the two ends disagree in the customer's hands.
VECTORS = {
    (ROUTING, BOX): "GZ7ZQ-85D9E",
    (ZEROS, ZEROS): "PWNGB-4PMJD",
    (ONES, ONES): "T7V6S-G2YQW",
    (BOX, ROUTING): "6Z2XJ-YVYHD",
}


def test_the_vectors_the_swift_side_must_reproduce():
    """Mutation: change CONTEXT, the slice width, the radix or the group size -> red, and the Swift
    test stays green, which is exactly the split-brain this pins against."""
    for (routing, box), expected in VECTORS.items():
        assert fp.fingerprint(routing, box) == expected, (routing[:8], box[:8])


def test_the_two_keys_are_not_interchangeable():
    """Both keys arrive by the same route, so authenticating one and not the other would leave the
    other substitutable. Mutation: hash only the box key -> red.
    """
    assert fp.fingerprint(ROUTING, BOX) != fp.fingerprint(BOX, ROUTING)


def test_changing_one_bit_of_either_key_changes_the_fingerprint():
    """Mutation: return a constant -> red."""
    base = fp.fingerprint(ROUTING, BOX)
    for i in (0, 31):
        for which in (0, 1):
            raw = [bytearray(base64.b64decode(ROUTING)), bytearray(base64.b64decode(BOX))]
            raw[which][i] ^= 0x01
            flipped = fp.fingerprint(base64.b64encode(raw[0]).decode(), base64.b64encode(raw[1]).decode())
            assert flipped != base, f"a flipped bit in key {which} byte {i} did not change the fingerprint"


def test_shape_is_ten_characters_in_two_groups_from_the_no_confusables_alphabet():
    """Mutation: use hex, or drop the hyphen -> red. The alphabet must be the one the rest of the
    product already uses for things a customer types and reads aloud."""
    got = fp.fingerprint(ROUTING, BOX)
    assert len(got) == 11 and got[5] == "-"
    body = got.replace("-", "")
    assert len(body) == fp.LENGTH
    assert all(c in fp.ALPHABET for c in body)
    for c in "ILO01":
        assert c not in fp.ALPHABET


def test_the_alphabet_is_the_pair_codes_own_so_the_two_cannot_drift():
    """Mutation: hand-copy a different alphabet into the fingerprint module -> red."""
    assert fp.ALPHABET == rpc.ALPHABET


def test_a_key_that_is_not_thirty_two_bytes_of_base64_gets_no_fingerprint():
    """A plausible-looking code for an unusable key would have the customer compare two strings and
    learn nothing. Mutation: fall back to hashing whatever parsed -> red."""
    short = base64.b64encode(bytes(31)).decode()
    long = base64.b64encode(bytes(33)).decode()
    assert fp.fingerprint(short, BOX) is None
    assert fp.fingerprint(ROUTING, long) is None
    assert fp.fingerprint("not base64 at all!", BOX) is None
    assert fp.fingerprint("", "") is None


def test_it_is_stable_across_calls():
    assert fp.fingerprint(ROUTING, BOX) == fp.fingerprint(ROUTING, BOX)
