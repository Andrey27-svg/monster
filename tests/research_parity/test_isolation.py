from pathlib import Path


def test_parity_package_is_not_imported_by_runtime_paths() -> None:
    roots = [Path("src/monster/api"), Path("src/monster/forward"), Path("src/monster/decision"),
             Path("src/monster/risk"), Path("src/monster/runtime")]
    offenders = []
    for root in roots:
        for path in root.rglob("*.py"):
            if "monster.research_parity" in path.read_text(encoding="utf-8"):
                offenders.append(str(path))
    assert offenders == []
