"""Synchronous PostgreSQL connection management using Psycopg 3."""

from collections.abc import Iterator
from contextlib import contextmanager

import psycopg

from backend.core.config import db_config

CONNECT_TIMEOUT_SECONDS = 10


@contextmanager
def get_db_connection() -> Iterator[psycopg.Connection]:
    """Yield a managed PostgreSQL connection with automatic transaction handling.

    Commits the transaction on normal exit, rolls back if an exception occurs,
    propagates the exception to the caller, and always closes the connection.

    Connection pooling can be introduced behind this context manager later
    without changing repository code.
    """
    conn = psycopg.connect(
        host=db_config.host,
        port=db_config.port,
        dbname=db_config.name,
        user=db_config.user,
        password=db_config.password,
        sslmode=db_config.ssl_mode,
        connect_timeout=CONNECT_TIMEOUT_SECONDS,
    )
    try:
        yield conn
        conn.commit()
    except Exception:
        if not conn.closed:
            conn.rollback()
        raise
    finally:
        if not conn.closed:
            conn.close()
