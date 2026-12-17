import json
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from app import main
from app.db.database import create_database_engine, get_db


@pytest.fixture(autouse=True)
def _isolate_live_env(monkeypatch):
    """默认在测试中关闭 LIVE API 与真实 LLM，防止读取开发者 .env 消耗额度或破坏确定性测试。"""
    monkeypatch.setenv("SMARTTRIP_LIVE", "0")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)


@pytest.fixture
def database(tmp_path, monkeypatch):
    engine = create_database_engine(f"sqlite:///{tmp_path / 'test.db'}")
    monkeypatch.setattr(main, "engine", engine)

    def get_test_db():
        with Session(engine) as db:
            yield db

    main.app.dependency_overrides[get_db] = get_test_db
    try:
        yield engine
    finally:
        main.app.dependency_overrides.pop(get_db)
        engine.dispose()


@pytest.fixture(scope="session")
def tokyo_examples():
    path = Path(__file__).resolve().parents[2] / "docs" / "examples" / "tokyo-first-round.json"
    return json.loads(path.read_text(encoding="utf-8"))
