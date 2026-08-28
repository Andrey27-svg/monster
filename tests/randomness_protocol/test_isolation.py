from pathlib import Path


def test_randomness_protocol_is_not_imported_by_production_paths() -> None:
    roots = [
        Path("src/monster/api"), Path("src/monster/runtime"), Path("src/monster/forward"),
        Path("src/monster/decision"), Path("src/monster/risk"), Path("src/monster/paper"),
        Path("src/monster/market"), Path("src/monster/features"), Path("src/monster/scanner"),
    ]
    offenders = []
    for root in roots:
        for path in root.rglob("*.py"):
            if "monster.randomness_protocol" in path.read_text(encoding="utf-8"):
                offenders.append(str(path))
    assert offenders == []
