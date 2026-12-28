"""Administration: users, clients, client assignments (admin/manager only)."""
import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.security import get_current_user, hash_password, require_roles
from app.db.models import AuditLog, Client, ClientAssignment, User
from app.db.session import get_db
from app.schemas.schemas import AssignIn, ClientCreate, ClientOut, UserCreate, UserOut, UserUpdate
from app.services.dedup_service import accessible_client_ids

router = APIRouter(tags=["admin"])


@router.get("/users", response_model=list[UserOut])
def list_users(db: Session = Depends(get_db), _: User = Depends(require_roles("admin", "manager"))):
    return db.scalars(select(User).order_by(User.name)).all()


@router.post("/users", response_model=UserOut, status_code=201)
def create_user(body: UserCreate, db: Session = Depends(get_db), admin: User = Depends(require_roles("admin"))):
    user = User(email=body.email.lower(), name=body.name, role=body.role,
                password_hash=hash_password(body.password))
    db.add(user)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "A user with this email already exists")
    db.add(AuditLog(user_id=admin.id, action="user_created", detail={"email": user.email, "role": user.role}))
    db.commit()
    return user


@router.patch("/users/{user_id}", response_model=UserOut)
def update_user(user_id: uuid.UUID, body: UserUpdate, db: Session = Depends(get_db),
                admin: User = Depends(require_roles("admin"))):
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(404, "User not found")
    if user.id == admin.id and (body.is_active is False or (body.role and body.role != "admin")):
        raise HTTPException(400, "You cannot disable or demote your own account")
    for field, value in body.model_dump(exclude_unset=True).items():
        setattr(user, field, value)
    db.add(AuditLog(user_id=admin.id, action="user_updated", detail={"user": str(user.id), **body.model_dump(exclude_unset=True)}))
    db.commit()
    return user


@router.get("/clients", response_model=list[ClientOut])
def list_clients(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    visible = accessible_client_ids(db, user)
    q = select(Client).order_by(Client.name)
    if visible is not None:
        q = q.where(Client.id.in_(visible))
    return db.scalars(q).all()


@router.post("/clients", response_model=ClientOut, status_code=201)
def create_client(body: ClientCreate, db: Session = Depends(get_db),
                  user: User = Depends(require_roles("admin", "manager"))):
    client = Client(name=body.name.strip())
    db.add(client)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "A client with this name already exists")
    db.add(AuditLog(user_id=user.id, action="client_created", detail={"name": client.name}))
    db.commit()
    return client


@router.post("/clients/{client_id}/assignments", status_code=204)
def assign_user(client_id: uuid.UUID, body: AssignIn, db: Session = Depends(get_db),
                admin: User = Depends(require_roles("admin", "manager"))):
    if not db.get(Client, client_id) or not db.get(User, body.user_id):
        raise HTTPException(404, "Client or user not found")
    if not db.get(ClientAssignment, (body.user_id, client_id)):
        db.add(ClientAssignment(user_id=body.user_id, client_id=client_id))
        db.commit()
