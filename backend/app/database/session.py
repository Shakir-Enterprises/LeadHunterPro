"""SQLAlchemy session management.

Provides a reusable ``SessionLocal`` factory and a FastAPI dependency
``get_db`` that yields a database session and guarantees closure.
"""

import logging
import sqlite3

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings

logger = logging.getLogger(__name__)

engine = create_engine(
    settings.DATABASE_URL,
    echo=False,
)

SessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine,
)


def get_db() -> Session:
    """Yield a database session and ensure it is closed afterwards.

    Yields:
        Session: A SQLAlchemy database session.
    """
    db: Session = SessionLocal()
    try:
        yield db
    except OperationalError as error:
        if isinstance(error.orig, sqlite3.OperationalError) and str(error.orig).startswith("no such table:"):
            db.rollback()
            logger.warning("Legacy SQLAlchemy database schema is not initialized")
            raise HTTPException(503, "Legacy database storage is not initialized.") from None
        raise
    finally:
        db.close()
