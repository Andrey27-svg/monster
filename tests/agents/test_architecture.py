from pathlib import Path


def test_agents_have_no_financial_mutation_dependency_or_capability():
    root = Path(__file__).parents[2] / "src" / "monster" / "agents"
    text = "\n".join(path.read_text(encoding="utf-8") for path in root.glob("*.py"))
    forbidden_imports = (
        "from monster.paper", "import monster.paper",
        "from monster.risk", "import monster.risk",
        "from monster.decision", "import monster.decision",
        "from monster.storage", "from sqlalchemy",
    )
    assert not any(value in text for value in forbidden_imports)
    assert "filesystem" not in text.lower()


def test_agent_api_exposes_no_write_endpoint():
    app = (Path(__file__).parents[2] / "src" / "monster" / "api" / "app.py").read_text(encoding="utf-8")
    assert '@app.post("/agents' not in app
    assert '@app.delete("/agents' not in app
    assert '@app.put("/agents' not in app
