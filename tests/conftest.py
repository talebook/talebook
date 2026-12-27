import os
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url


@pytest.fixture
def mysql_engine():
    test_url = os.environ.get("TALEBOOK_TEST_MYSQL_URL")
    if not test_url:
        pytest.skip("set TALEBOOK_TEST_MYSQL_URL to a MySQL 8 test server with CREATE DATABASE permission")
    url = make_url(test_url)
    database = f"talebook_test_{uuid4().hex}"
    server = create_engine(url)
    with server.begin() as connection:
        connection.exec_driver_sql(f"CREATE DATABASE {database} CHARACTER SET utf8mb4")
    engine = create_engine(url.set(database=database))
    try:
        yield engine
    finally:
        engine.dispose()
        with server.begin() as connection:
            connection.exec_driver_sql(f"DROP DATABASE {database}")
        server.dispose()
