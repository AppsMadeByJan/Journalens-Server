"""Shared FastAPI dependencies: DB session + authenticated-user resolution."""
from fastapi import Cookie, Depends, HTTPException, status
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings
from app.db import SessionLocal, get_db
from app.models import User
from app.security import InvalidToken, decode_session_token

# get_db is re-exported here for convenience so routers only need one import
# line ("from app.deps import get_db, get_current_user").
__all__ = ["get_db", "get_current_user", "get_session_factory"]

_settings = get_settings()


def get_current_user(
    db: Session = Depends(get_db),
    session_cookie: str | None = Cookie(default=None, alias=_settings.jwt_cookie_name),
) -> User:
    token = session_cookie
    raise_unauthenticated = HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Niet ingelogd")

    if token is None:
        raise raise_unauthenticated

    try:
        payload = decode_session_token(token)
    except InvalidToken:
        raise raise_unauthenticated

    user = db.get(User, int(payload["sub"]))
    if user is None:
        raise raise_unauthenticated
    return user


def get_session_factory() -> sessionmaker:
    """Returns the sessionmaker itself, not an opened session — for code that
    needs to open its own session *later*, after the request (and its get_db
    session) has already finished. BackgroundTasks are the case that matters
    here: a Day One import outlives the HTTP request that started it.

    Depends() lets tests override this the same way they override get_db, so
    a background task opens sessions against the test database instead of
    the real one — see tests/conftest.py.
    """
    return SessionLocal
