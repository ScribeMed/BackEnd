from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from api.dependencies import get_current_user_optional, require_role
from core.database import get_db
from core.security import Role, create_access_token, hash_password, verify_password
from models.access import AccessLog
from models.user import User

router = APIRouter(prefix="/auth", tags=["auth"])


def _registrar_acceso(
    db: Session, username: str, accion: str, user_id: int | None = None
) -> None:
    """Registra una accion de acceso (HU24). Nunca bloquea la operacion
    principal: si el log falla, el login/registro sigue funcionando.
    """
    try:
        db.add(AccessLog(user_id=user_id, username=username, accion=accion))
        db.commit()
    except Exception:  # pragma: no cover - tolerancia a fallos del log
        db.rollback()


class RegisterRequest(BaseModel):
    username: str = Field(min_length=3, max_length=50)
    full_name: str = Field(min_length=3, max_length=120)
    password: str = Field(min_length=8, max_length=128)
    role: Role = Role.medico


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    username: str
    role: str


@router.post("/register", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
def register(
    body: RegisterRequest,
    db: Session = Depends(get_db),
    current: User | None = Depends(get_current_user_optional),
) -> TokenResponse:
    # HU23: registrar usuarios con rol admin solo esta permitido a admins.
    if body.role is Role.admin and (current is None or current.role != Role.admin.value):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No cuenta con permisos para realizar esta acción",
        )

    if db.query(User).filter(User.username == body.username).first():
        raise HTTPException(status_code=409, detail="El usuario ya existe")

    user = User(
        username=body.username,
        full_name=body.full_name,
        hashed_password=hash_password(body.password),
        role=body.role.value,
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    _registrar_acceso(db, user.username, "registro", user.id)

    token = create_access_token(subject=user.username, role=Role(user.role))
    return TokenResponse(access_token=token, username=user.username, role=user.role)


@router.post("/login", response_model=TokenResponse)
def login(
    form: OAuth2PasswordRequestForm = Depends(), db: Session = Depends(get_db)
) -> TokenResponse:
    user = db.query(User).filter(User.username == form.username).first()
    if user is None or not verify_password(form.password, user.hashed_password):
        _registrar_acceso(db, form.username, "login_fallido")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Usuario o contrasena incorrectos",
        )

    _registrar_acceso(db, user.username, "login", user.id)
    token = create_access_token(subject=user.username, role=Role(user.role))
    return TokenResponse(access_token=token, username=user.username, role=user.role)


class AccessLogResponse(BaseModel):
    id: int
    username: str
    accion: str
    created_at: str


@router.get("/access-log", response_model=list[AccessLogResponse])
def get_access_log(
    db: Session = Depends(get_db),
    _: User = Depends(require_role(Role.admin)),
) -> list[AccessLogResponse]:
    """HU24: auditoria de accesos (usuario/fecha/accion) — solo admin."""
    rows = (
        db.query(AccessLog).order_by(AccessLog.created_at.desc()).limit(100).all()
    )
    return [
        AccessLogResponse(
            id=r.id,
            username=r.username,
            accion=r.accion,
            created_at=r.created_at.isoformat(),
        )
        for r in rows
    ]
