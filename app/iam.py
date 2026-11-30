"""身份与权限（S2-IAM 的本地接口桩）。

真实 IAM 尚未联调，这里用请求头模拟身份解析，契约与平台其他工单保持一致：
  X-Actor-Id    操作人 ID
  X-Actor-Roles 逗号分隔的角色列表
  X-Site-Id     场地 ID
  X-Org-Id      组织 ID

对接真实 IAM 时替换 resolve_principal() 即可，其余代码不感知差异。
"""
from __future__ import annotations

from dataclasses import dataclass

from fastapi import Header

from app.errors import AppError

PERM_APPROVE = "doc.quote.approve"
PERM_CREATE = "doc.quote.write"

# 视为拥有全部报价权限的角色
SUPER_ROLES = {"admin", "platform_admin", "quote_admin"}


@dataclass(frozen=True)
class Principal:
    """当前操作人。"""

    user_id: str
    org_id: str
    site_id: str
    roles: tuple[str, ...]

    def has(self, permission: str) -> bool:
        if permission in self.roles:
            return True
        if any(role in SUPER_ROLES for role in self.roles):
            return True
        if permission == PERM_CREATE and PERM_APPROVE in self.roles:
            return True
        return False


def resolve_principal(
    x_actor_id: str | None = Header(default=None, alias="X-Actor-Id"),
    x_actor_roles: str | None = Header(default=None, alias="X-Actor-Roles"),
    x_site_id: str | None = Header(default=None, alias="X-Site-Id"),
    x_org_id: str | None = Header(default=None, alias="X-Org-Id"),
) -> Principal:
    """把请求头解析成 Principal；缺省给一组本地开发身份。"""
    user_id = (x_actor_id or "").strip() or "user-dev"
    roles = tuple(part.strip() for part in (x_actor_roles or "").split(",") if part.strip())
    if not roles:
        roles = (PERM_CREATE, PERM_APPROVE)
    site_id = (x_site_id or "").strip() or "site-0001"
    org_id = (x_org_id or "").strip() or "org-0001"
    return Principal(user_id=user_id, org_id=org_id, site_id=site_id, roles=roles)


def require(principal: Principal, permission: str) -> None:
    """权限不足直接 403。"""
    if not principal.has(permission):
        raise AppError(403, "permission_denied", "缺少权限：" + permission)
