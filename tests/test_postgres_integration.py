import os
import pytest
from sqlalchemy import create_engine,text

@pytest.mark.skipif(not os.getenv("TEST_DATABASE_URL"),reason="Set TEST_DATABASE_URL to a dedicated PostgreSQL test DB")
def test_postgres_connection():
    engine=create_engine(os.environ["TEST_DATABASE_URL"])
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT 1"))==1
