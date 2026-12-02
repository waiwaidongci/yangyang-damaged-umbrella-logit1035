import os

os.environ.setdefault("DATABASE_URL", "postgresql://lab@127.0.0.1:55432/lab")
os.environ.setdefault("JWT_SECRET", "sampling-audit-test-secret-0123456789abcdef")
os.environ["SEED_DEMO"] = "false"

import psycopg  # noqa: E402


def _database_ready():
    try:
        with psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=2) as conn:
            conn.execute("SELECT 1")
        return True
    except Exception:
        return False


DB_AVAILABLE = _database_ready()
