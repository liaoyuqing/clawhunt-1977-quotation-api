"""身份与权限（S2-IAM 的本地接口桩）。

真实 IAM 尚未联调，这里用请求头模拟身份解析，契约与平台其他工单保持一致：
  X-Actor-Id    操作人 ID
  X-Actor-Roles 逗号分隔的角色列表（必填）
  X-Site-Id     场地 ID
  X-Org-Id      组织 ID

信任边界：这些头只应由网关在验签后覆盖写入。因此本桩**不给缺省身份、不给缺省角色**，
缺失时直接 401，绝不隐式授予任何权限；权限判定只做收紧。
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
    """把请求头解析成 Principal。

    三类头缺失或为空一律 401 unauthenticated，不存在本地缺省身份、也不存在缺省角色：
    身份只能由网关写入，任何一条缺失都不该被静默降级成一个有权账号。
    """
    user_id = (x_actor_id or "").strip()
    roles = tuple(part.strip() for part in (x_actor_roles or "").split(",") if part.strip())
    site_id = (x_site_id or "").strip()
    org_id = (x_org_id or "").strip()
    if not user_id or not roles or not site_id or not org_id:
        raise AppError(401, "unauthenticated", "缺少网关注入的身份头：X-Actor-Id / X-Actor-Roles / X-Site-Id / X-Org-Id。")
    return Principal(user_id=user_id, org_id=org_id, site_id=site_id, roles=roles)


def require(principal: Principal, permission: str) -> None:
    """权限不足直接 403。"""
    if not principal.has(permission):
        raise AppError(403, "permission_denied", "缺少权限：" + permission)
