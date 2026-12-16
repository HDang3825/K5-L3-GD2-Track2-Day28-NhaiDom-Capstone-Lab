"""Hợp đồng JWT và ma trận quyền dùng chung cho backend, MCP server và research-agent.

Mỗi service tự gọi verify() trên token nhận được; không service nào tin kết quả kiểm của service khác.
"""
import os
import time
from dataclasses import dataclass

import jwt

ISSUER = "vin-day28"
ALGORITHM = "HS256"
ROLES = frozenset({"viewer", "analyst", "admin", "research"})

_STAFF = frozenset({"viewer", "analyst", "admin"})
_WRITERS = frozenset({"analyst", "admin"})
TOOL_ROLES: dict[str, frozenset[str]] = {
    "describe_dataset": ROLES,
    "read_crm": _STAFF,
    "read_erp": _WRITERS,
    "query_gold": _STAFF,
    "get_lineage": _STAFF,
    "search_documents": ROLES,
    "get_document": ROLES,
    "create_credit_request": _WRITERS,
    "run_python": _STAFF,
    "ask_research_agent": _WRITERS,
}

# Các min_role mà từng vai trò được đọc. `research` ngang analyst: chỉ analyst và admin
# được gọi research-agent, nên người gọi không đọc được gì vượt quyền của chính mình.
_READABLE_MIN_ROLES: dict[str, tuple[str, ...]] = {
    "viewer": ("viewer",),
    "analyst": ("viewer", "analyst"),
    "research": ("viewer", "analyst"),
    "admin": ("viewer", "analyst", "admin"),
}


class Unauthorized(Exception):
    """Không có token hoặc token không hợp lệ (HTTP 401)."""


class Forbidden(Exception):
    """Token hợp lệ nhưng không đủ quyền (HTTP 403)."""


@dataclass(frozen=True)
class Claims:
    sub: str
    role: str


def _secret(secret: str | None = None) -> str:
    if secret is None:
        secret = os.environ["JWT_SECRET"]
    if len(secret) < 32:
        raise RuntimeError("JWT_SECRET phải dài ít nhất 32 ký tự")
    return secret


def issue(sub: str, role: str, ttl: int = 3600, *, secret: str | None = None) -> str:
    if role not in ROLES:
        raise ValueError(f"vai trò không hợp lệ: {role}")
    now = int(time.time())
    payload = {"iss": ISSUER, "sub": sub, "role": role, "iat": now, "exp": now + ttl}
    return jwt.encode(payload, _secret(secret), algorithm=ALGORITHM)


def verify(token: str, *, secret: str | None = None) -> Claims:
    try:
        payload = jwt.decode(
            token,
            _secret(secret),
            algorithms=[ALGORITHM],
            issuer=ISSUER,
            options={"require": ["exp", "iat", "iss", "sub", "role"]},
        )
    except jwt.PyJWTError as error:
        raise Unauthorized(f"token không hợp lệ ({type(error).__name__})") from None
    if not payload["sub"]:
        raise Unauthorized("token thiếu định danh người dùng")
    role = payload["role"]
    if not isinstance(role, str) or role not in ROLES:
        raise Forbidden("vai trò trong token không được công nhận")
    return Claims(sub=payload["sub"], role=role)


def verify_header(authorization: str | None) -> Claims:
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise Unauthorized("thiếu header Authorization: Bearer <token>")
    return verify(token.strip())


def require_tool(claims: Claims, tool: str) -> None:
    if claims.role not in TOOL_ROLES[tool]:
        raise Forbidden(f"vai trò {claims.role} không được dùng {tool}")


def readable_min_roles(role: str) -> list[str]:
    return list(_READABLE_MIN_ROLES[role])
