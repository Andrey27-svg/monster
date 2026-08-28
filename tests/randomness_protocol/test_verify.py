import json
from pathlib import Path

import pytest

from monster.randomness_protocol.verify import ProtocolVerificationError, verify_protocol


ARTIFACT = Path("research/protocols/randomness-challenge-v1.json")


def test_tampered_artifact_fails_closed(tmp_path: Path) -> None:
    payload = json.loads(ARTIFACT.read_text(encoding="utf-8"))
    payload["protocol"]["inference"]["alpha"] = "0.01"
    path = tmp_path / "tampered.json"
    path.write_text(json.dumps(payload, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    with pytest.raises(ProtocolVerificationError):
        verify_protocol(path)


def test_crlf_or_noncanonical_format_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "crlf.json"
    path.write_bytes(ARTIFACT.read_bytes().replace(b"\n", b"\r\n"))
    with pytest.raises(ProtocolVerificationError, match="LF"):
        verify_protocol(path)
