from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.rate_limit import check_rate_limit
from app.core.security import (
    create_token, decode_token, get_current_user, verify_password,
)
from app.db.models import AuditLog, User
from app.db.session import get_db
from app.schemas.schemas import LoginIn, RefreshIn, TokenOut, UserOut

router = APIRouter(prefix="/auth", tags=["auth"])

# Hash of a throwaway password: verified when the email is unknown, so response
# time does not reveal which emails exist.
_DUMMY_HASH = None


def _authenticate(db: Session, request: Request, email: str, password: str) -> User:
    ip = request.client.host if request.client else "unknown"
    check_rate_limit(f"login:{ip}:{email.lower()}", limit=10, window_seconds=300)
    user = db.scalar(select(User).where(User.email == email.lower()))
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        from app.core.security import hash_password
        _DUMMY_HASH = hash_password("not-a-real-password")
    ok = verify_password(password, user.password_hash if user else _DUMMY_HASH)
    if not user or not ok or not user.is_active:
        db.add(AuditLog(user_id=user.id if user else None, action="login_failed", detail={"email": email}))
        db.commit()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Incorrect email or password")
    db.add(AuditLog(user_id=user.id, action="login"))
    db.commit()
    return user


def _tokens(user: User) -> TokenOut:
    return TokenOut(access_token=create_token(user.id, "access"), refresh_token=create_token(user.id, "refresh"))


@router.post("/login", response_model=TokenOut)
def login(body: LoginIn, request: Request, db: Session = Depends(get_db)):
    return _tokens(_authenticate(db, request, body.email, body.password))


@router.post("/login-form", response_model=TokenOut, include_in_schema=False)
def login_form(request: Request, form: OAuth2PasswordRequestForm = Depends(), db: Session = Depends(get_db)):
    """Used by the Swagger 'Authorize' button at /docs."""
    return _tokens(_authenticate(db, request, form.username, form.password))


@router.post("/refresh", response_model=TokenOut)
def refresh(body: RefreshIn, db: Session = Depends(get_db)):
    user = db.get(User, decode_token(body.refresh_token, "refresh"))
    if not user or not user.is_active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Account not found or disabled")
    return _tokens(user)


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)):
    return user
