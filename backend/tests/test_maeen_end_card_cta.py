"""Migration 0041: Maeen's stored end-card CTA is the current one."""
import importlib.util
from pathlib import Path

MIGRATION = (Path(__file__).resolve().parents[1]
             / "migrations" / "versions" / "0041_maeen_end_card_cta.py")


def _load():
    spec = importlib.util.spec_from_file_location("migration_0041", MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_maeen_end_card_cta_migration(monkeypatch):
    module = _load()
    assert module.revision == "0041"
    assert module.down_revision == "0040"

    statements = []
    monkeypatch.setattr(module.op, "execute",
                        lambda statement: statements.append(str(statement)))
    module.upgrade()

    assert len(statements) == 1
    sql = statements[0]
    assert "UPDATE brand_profiles" in sql
    assert "https://getmaeen.com/" in sql
    assert "خطة مجانية: 30 دقيقة كل شهر" in sql
    assert "maeen.app" not in sql.lower()
    assert "7 أيام" not in sql
