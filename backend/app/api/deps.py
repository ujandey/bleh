"""Request dependencies: DB session, demo-mode identity and role checks, consistent errors."""
from __future__ import annotations

from fastapi import Depends, Header, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.session import get_db
from app.models import Project, User


class APIError(HTTPException):
    def __init__(self, status: int, code: str, message: str, details=None):
        super().__init__(status_code=status, detail={"code": code, "message": message, "details": details})


def current_user(x_rakshak_user: str | None = Header(default=None), db: Session = Depends(get_db)) -> User:
    """Demo-mode identity: the UI sends the selected user's username in X-Rakshak-User.
    Production deployments must replace this with SSO/OIDC (see documentation/limitations.md)."""
    username = x_rakshak_user or "viewer"
    user = db.execute(select(User).where(User.username == username)).scalar_one_or_none()
    if user is None:
        raise APIError(401, "unknown_user", f"unknown user '{username}'")
    return user


def require_role(*roles: str):
    def dep(user: User = Depends(current_user)) -> User:
        if user.role not in roles:
            raise APIError(403, "forbidden", f"role '{user.role}' may not perform this action; requires {', '.join(roles)}")
        return user
    return dep


def get_project(project_id: int, db: Session = Depends(get_db)) -> Project:
    p = db.get(Project, project_id)
    if p is None:
        raise APIError(404, "not_found", f"project {project_id} not found")
    return p
