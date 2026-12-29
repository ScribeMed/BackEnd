from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from jose import JWTError
from sqlalchemy.orm import Session

from core.database import get_db
from core.errores import MSG_SIN_PERMISOS
from core.security import Role, TokenPayload, decode_access_token
from models.user import User

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login")
oauth2_scheme_optional = OAuth2PasswordBearer(
    tokenUrl="/api/v1/auth/login", auto_error=False
)


def get_current_user(
    token: str = Depends(oauth2_scheme), db: Session = Depends(get_db)
) -> User:
    """Extrae el usuario actual desde el JWT."""
    credentials_error = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="No autenticado",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload: TokenPayload = decode_access_token(token)
    except JWTError:
        raise credentials_error from None

    user = db.query(User).filter(User.username == payload.sub).first()
    if user is None:
        raise credentials_error
    return user


def get_current_user_optional(
    token: str | None = Depends(oauth2_scheme_optional),
    db: Session = Depends(get_db),
) -> User | None:
    """Como get_current_user pero devuelve None si no hay token valido.

    Usado en /register: el registro es exclusivo del admin (HU23); sin
    sesion o sin rol admin se responde 403.
    """
    if token is None:
        return None
    try:
        payload: TokenPayload = decode_access_token(token)
    except JWTError:
        return None
    return db.query(User).filter(User.username == payload.sub).first()


def require_role(*roles: Role):
    """Factory de dependencia que restringe por rol."""

    def checker(current_user: User = Depends(get_current_user)) -> User:
        if current_user.role not in {r.value for r in roles}:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=MSG_SIN_PERMISOS,
            )
        return current_user

    return checker
