from pathlib import Path


def test_challenge_tape_is_not_imported_by_production_paths() -> None:
    roots = [
        Path("src/monster/api"), Path("src/monster/runtime"), Path("src/monster/forward"),
        Path("src/monster/decision"), Path("src/monster/risk"), Path("src/monster/paper"),
        Path("src/monster/market"),
    ]
    offenders = []
    for root in roots:
        for path in root.rglob("*.py"):
            if "monster.challenge_tape" in path.read_text(encoding="utf-8"):
                offenders.append(str(path))
    assert offenders == []
