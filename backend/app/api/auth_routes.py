import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import security
from app.auth import client_ip
from app.config import settings
from app.db import get_session
from app.models import AuditEvent, User, UserSession

router = APIRouter()


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=200)


class PasswordIn(BaseModel):
    current: str
    new: str = Field(max_length=200)


class UserIn(BaseModel):
    username: str = Field(min_length=2, max_length=80, pattern=r"^[A-Za-z0-9_.@-]+$")
    name: str = Field(default="", max_length=120)
    role: str = Field(pattern="^(admin|reviewer|editor)$")
    password: str = Field(max_length=200)


class UserPatch(BaseModel):
    name: str | None = Field(default=None, max_length=120)
    role: str | None = Field(default=None, pattern="^(admin|reviewer|editor)$")
    active: bool | None = None
    password: str | None = Field(default=None, max_length=200)


def _user_out(u: User) -> dict:
    return {"id": str(u.id), "username": u.username, "name": u.name, "role": u.role,
            "role_ar": security.ROLE_AR.get(u.role, u.role), "active": u.active,
            "last_login_at": u.last_login_at.isoformat() if u.last_login_at else None}


def _log(session: Session, request: Request, action: str, status: int, user: User | None = None, username: str = ""):
    session.add(AuditEvent(user_id=user.id if user else None, username=user.username if user else username[:80],
                           action=action, method=request.method, path=request.url.path, params={}, status=status,
                           ip=client_ip(request)))
    session.commit()


@router.post("/auth/login")
def login(body: LoginIn, request: Request, response: Response, session: Session = Depends(get_session, scope="function")):
    key = f"{client_ip(request)}|{body.username.lower()}"
    if not security.login_attempt(session, key):  # reserved before checking: parallel guesses cannot slip past
        raise HTTPException(429, "محاولات كثيرة خاطئة؛ انتظر 15 دقيقة ثم حاول مرة أخرى")
    user = session.scalar(select(User).where(User.username == body.username.strip()))
    if user is None or not user.active or not security.verify_password(body.password, user.password_hash):
        _log(session, request, "login_failed", 401, username=body.username)  # the reserved attempt stays
        raise HTTPException(401, "اسم المستخدم أو كلمة المرور غير صحيحة")
    security.login_ok(session, key)
    token, csrf = security.create_session(session, user, client_ip(request), request.headers.get("user-agent", ""))
    secure = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https" \
        or settings.public_base_url.startswith("https")
    response.set_cookie(security.SESSION_COOKIE, token, max_age=security.SESSION_DAYS * 86400, httponly=True,
                        secure=secure, samesite="lax", path="/")
    _log(session, request, "login", 200, user)
    return {"user": _user_out(user), "csrf": csrf, "auth": True}


@router.post("/auth/logout")
def logout(request: Request, response: Response, session: Session = Depends(get_session, scope="function")):
    token = request.cookies.get(security.SESSION_COOKIE)
    if token:
        security.end_session(session, token)
    response.delete_cookie(security.SESSION_COOKIE, path="/")
    return {"ok": True}


@router.get("/auth/me")
def me(request: Request, session: Session = Depends(get_session, scope="function")):
    """Public: tells the UI whether to show the login page."""
    if not security.users_exist(session):
        return {"auth": bool(settings.app_password), "user": None, "csrf": "", "mode": "legacy" if settings.app_password else "open"}
    token = request.cookies.get(security.SESSION_COOKIE)
    p = security.principal_from_token(session, token) if token else None
    if p is None:
        return {"auth": True, "user": None, "csrf": "", "mode": "users"}
    return {"auth": True, "user": _user_out(session.get(User, uuid.UUID(p.id))), "csrf": p.csrf, "mode": "users"}


@router.post("/auth/password")
def change_password(body: PasswordIn, session: Session = Depends(get_session, scope="function")):
    p = security.current.get()
    if p is None or not p.id:
        raise HTTPException(400, "سجّل الدخول بحساب مستخدم أولًا")
    user = session.get(User, uuid.UUID(p.id))
    if not security.verify_password(body.current, user.password_hash):
        raise HTTPException(400, "كلمة المرور الحالية غير صحيحة")
    if problem := security.password_problem(body.new):
        raise HTTPException(422, problem)
    user.password_hash = security.hash_password(body.new)
    session.commit()
    return {"ok": True}


# ---------------------------------------------------------------- users (admin)

@router.get("/users")
def list_users(session: Session = Depends(get_session, scope="function")):
    return [_user_out(u) for u in session.scalars(select(User).order_by(User.created_at))]


@router.post("/users", status_code=201)
def create_user(body: UserIn, session: Session = Depends(get_session, scope="function")):
    if session.scalar(select(User).where(User.username == body.username)):
        raise HTTPException(409, "اسم المستخدم مستخدم من قبل")
    if problem := security.password_problem(body.password):
        raise HTTPException(422, problem)
    u = User(username=body.username, name=body.name, role=body.role, password_hash=security.hash_password(body.password))
    session.add(u)
    session.commit()
    return _user_out(u)


def _active_admins(session: Session) -> int:
    return len(session.scalars(select(User.id).where(User.role == "admin", User.active.is_(True))).all())


@router.patch("/users/{user_id}")
def update_user(user_id: uuid.UUID, body: UserPatch, session: Session = Depends(get_session, scope="function")):
    u = session.get(User, user_id)
    if u is None:
        raise HTTPException(404, "user not found")
    losing_admin = u.role == "admin" and u.active and ((body.role and body.role != "admin") or body.active is False)
    if losing_admin and _active_admins(session) <= 1:
        raise HTTPException(409, "لا يمكن إزالة آخر مدير")
    if body.password is not None:
        if problem := security.password_problem(body.password):
            raise HTTPException(422, problem)
        u.password_hash = security.hash_password(body.password)
    for k in ("name", "role", "active"):
        if getattr(body, k) is not None:
            setattr(u, k, getattr(body, k))
    if body.active is False or body.password is not None:  # sign them out everywhere
        for s in session.scalars(select(UserSession).where(UserSession.user_id == u.id)):
            session.delete(s)
    session.commit()
    return _user_out(u)


class MembershipIn(BaseModel):
    project_ids: list[uuid.UUID] = Field(default_factory=list, max_length=500)


@router.get("/users/{user_id}/projects")
def user_projects(user_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
    """The projects this user works on (admins see every project whatever is set here)."""
    from app.models import ProjectMember

    u = session.get(User, user_id)
    if u is None:
        raise HTTPException(404, "user not found")
    ids = session.scalars(select(ProjectMember.project_id).where(ProjectMember.user_id == user_id)).all()
    return {"user_id": str(u.id), "all_projects": u.role == "admin", "project_ids": [str(i) for i in ids]}


@router.put("/users/{user_id}/projects")
def set_user_projects(user_id: uuid.UUID, body: MembershipIn, session: Session = Depends(get_session, scope="function")):
    from app.models import Project, ProjectMember

    u = session.get(User, user_id)
    if u is None:
        raise HTTPException(404, "user not found")
    wanted = set(body.project_ids)
    known = set(session.scalars(select(Project.id).where(Project.id.in_(wanted)))) if wanted else set()
    if wanted - known:
        raise HTTPException(422, "مشروع غير موجود")
    current = {m.project_id: m for m in session.scalars(select(ProjectMember).where(ProjectMember.user_id == user_id))}
    for pid, m in current.items():
        if pid not in wanted:
            session.delete(m)
    for pid in wanted - set(current):
        session.add(ProjectMember(project_id=pid, user_id=user_id))
    session.commit()
    return user_projects(user_id, session)


# ---------------------------------------------------------------- audit (admin)

@router.get("/audit")
def audit_log(limit: int = 200, user: str | None = None, project_id: str | None = None,
              before: datetime | None = None, session: Session = Depends(get_session, scope="function")):
    q = select(AuditEvent).order_by(AuditEvent.at.desc()).limit(min(max(limit, 1), 1000))
    if user:
        q = q.where(AuditEvent.username == user)
    if project_id:
        q = q.where(AuditEvent.project_id == project_id)
    if before:
        q = q.where(AuditEvent.at < before)
    return [{"at": e.at.isoformat(), "username": e.username, "action": e.action, "path": e.path,
             "params": e.params or {}, "status": e.status, "ip": e.ip} for e in session.scalars(q)]
