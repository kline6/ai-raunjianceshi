"""Divine 异步 DB 层。"""

# 副作用导入：注册全局 ``after_flush`` 审计监听器
#（``@event.listens_for(Session, ...)``），于是每个 session 都会发出 AuditLog 行。
# 不是 barrel —— 什么都不再导出（CLAUDE.md §2.2）。
import divine_db.audit

# 副作用导入：注册按模型的 ``before_insert`` 监听器，它们通过
# Postgres 的 ``generate_public_id`` 函数填充 ``public_id``。详见
# ``divine_db/public_id.py``。不是 barrel。
import divine_db.public_id  # noqa: F401

__version__ = "0.1.0"
