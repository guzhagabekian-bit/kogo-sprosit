"""Тесты работают на отдельной временной базе и без настоящего ИИ."""
import os
import tempfile

os.environ["DATABASE_URL"] = f"sqlite:///{tempfile.mkdtemp()}/test.db"
os.environ["AI_FAKE"] = "1"
