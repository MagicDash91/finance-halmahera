"""Each test session gets a fresh SQLite database seeded with the synthetic demo data; LLM is off (offline)."""
import os
import tempfile
from pathlib import Path

_tmp = Path(tempfile.mkdtemp(prefix="hms-finance-test-"))
os.environ["DATABASE_URL"] = f"sqlite:///{(_tmp / 'test.db').as_posix()}"
os.environ["ANTHROPIC_API_KEY"] = ""
os.environ["LANGSMITH_TRACING"] = "false"
os.environ["AUTOMATION_API_KEY"] = "test-key"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

SAMPLES = Path(__file__).resolve().parents[2] / "samples"


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as c:
        yield c


def as_user(username: str) -> dict:
    return {"X-User": username}


@pytest.fixture(scope="session")
def imported(client):
    """Upload the December statement once (account 1 = BCA Atmodirono)."""
    f = SAMPLES / "mutasi_bca_atmodirono_des2026.csv"
    r = client.post("/api/bank/import", headers=as_user("dewi"), data={"account_id": "1"},
                    files={"file": (f.name, f.read_bytes(), "text/csv")})
    assert r.status_code == 200, r.text
    return r.json()
