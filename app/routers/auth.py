"""Login/logout/me + password change + avatar. Single user, but modeled as a
real `users` table (see app/models.py) so multi-user is a migration, not a
rewrite."""
import logging

from PIL import UnidentifiedImageError
from fastapi import APIRouter, Depends, HTTPException, Request, Response, UploadFile, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.deps import get_current_user, get_db
from app.models import User
from app.rate_limit import limiter
from app.schemas import ChangePasswordRequest, LoginRequest, UserOut
from app.security import create_session_token, hash_password, verify_password
from app.services.thumbnails import delete_avatar, store_avatar

router = APIRouter(prefix="/api/auth", tags=["auth"])
logger = logging.getLogger("uvicorn.error")


def ensure_bootstrap_user(db: Session) -> None:
    """Create the single admin user from ADMIN_USERNAME/ADMIN_PASSWORD on first
    start. Only runs when the users table is empty — once the user exists,
    ADMIN_PASSWORD is never read again (change it via the app)."""
    settings = get_settings()
    if db.scalar(select(User).limit(1)) is not None:
        return
    if not settings.admin_password:
        logger.warning("No user yet: set ADMIN_PASSWORD and restart.")
        return
    user = User(username=settings.admin_username, password_hash=hash_password(settings.admin_password))
    db.add(user)
    db.commit()


def _set_session_cookie(response: Response, user: User) -> None:
    settings = get_settings()
    token = create_session_token(user.id, user.username)
    response.set_cookie(
        key=settings.jwt_cookie_name,
        value=token,
        max_age=settings.jwt_expires_minutes * 60,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="strict",
        path="/",
    )


@router.post("/login", response_model=UserOut)
@limiter.limit(get_settings().login_rate_limit)
def login(request: Request, response: Response, body: LoginRequest, db: Session = Depends(get_db)) -> User:
    user = db.scalar(select(User).where(User.username == body.username))
    if user is None or not verify_password(body.password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Onjuiste gebruikersnaam of wachtwoord")
    _set_session_cookie(response, user)
    return user


@router.post("/logout")
def logout(response: Response) -> dict:
    settings = get_settings()
    response.delete_cookie(key=settings.jwt_cookie_name, path="/")
    return {"status": "ok"}


@router.get("/me", response_model=UserOut)
def me(current_user: User = Depends(get_current_user)) -> User:
    return current_user


@router.post("/change-password")
def change_password(
    body: ChangePasswordRequest,
    response: Response,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    if not verify_password(body.current_password, current_user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Huidig wachtwoord klopt niet")
    current_user.password_hash = hash_password(body.new_password)
    db.add(current_user)
    db.commit()
    # Re-issue the cookie so the current session stays valid after the change.
    _set_session_cookie(response, current_user)
    return {"status": "ok"}


@router.post("/avatar", response_model=UserOut)
async def upload_avatar(
    file: UploadFile, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> User:
    try:
        avatar_path = store_avatar(current_user.id, await file.read())
    except UnidentifiedImageError:
        raise HTTPException(status_code=422, detail="Kon dit bestand niet als afbeelding lezen") from None
    current_user.avatar_path = avatar_path
    db.add(current_user)
    db.commit()
    db.refresh(current_user)
    return current_user


@router.delete("/avatar", response_model=UserOut)
def remove_avatar(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> User:
    delete_avatar(current_user.id)
    current_user.avatar_path = None
    db.add(current_user)
    db.commit()
    db.refresh(current_user)
    return current_user
