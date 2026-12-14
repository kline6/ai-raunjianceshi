"""模型注册表的副作用导入。

在这里导入每个模型模块，确保 SQLAlchemy 的声明式注册表（以及
因此 Alembic 自动生成）看到所有表。这不是 barrel —— 符号
不再导出（CLAUDE.md §2.2）。请从各自的模块导入模型，例如
``from divine_db.models.tenancy import Membership``。
"""

import divine_db.models.agent as _agent  # noqa: F401
import divine_db.models.agent_definition as _agent_definition  # noqa: F401
import divine_db.models.api_key as _api_key  # noqa: F401
import divine_db.models.audit as _audit  # noqa: F401
import divine_db.models.case as _case  # noqa: F401
import divine_db.models.code_export as _code_export  # noqa: F401
import divine_db.models.defect as _defect  # noqa: F401
import divine_db.models.document as _document  # noqa: F401
import divine_db.models.eval_run as _eval_run  # noqa: F401
import divine_db.models.generator_run as _generator_run  # noqa: F401
import divine_db.models.integration as _integration  # noqa: F401
import divine_db.models.invitation as _invitation  # noqa: F401
import divine_db.models.llm_config as _llm_config  # noqa: F401
import divine_db.models.mcp_provider as _mcp_provider  # noqa: F401
import divine_db.models.password_reset_request as _password_reset_request  # noqa: F401
import divine_db.models.plugin_manifest as _plugin_manifest  # noqa: F401
import divine_db.models.project as _project  # noqa: F401
import divine_db.models.prompt_experiment as _prompt_experiment  # noqa: F401
import divine_db.models.prompt_version as _prompt_version  # noqa: F401
import divine_db.models.recorder_session as _recorder_session  # noqa: F401
import divine_db.models.requirement as _requirement  # noqa: F401
import divine_db.models.run as _run  # noqa: F401
import divine_db.models.run_step_log as _run_step_log  # noqa: F401
import divine_db.models.tenancy as _tenancy  # noqa: F401
import divine_db.models.test_strategy as _test_strategy  # noqa: F401
import divine_db.models.user as _user  # noqa: F401
import divine_db.models.user_budget as _user_budget  # noqa: F401
import divine_db.models.variable as _variable  # noqa: F401
import divine_db.models.webhook_dispatch as _webhook_dispatch  # noqa: F401
import divine_db.models.workspace as _workspace  # noqa: F401
import divine_db.models.workspace_capability as _workspace_capability  # noqa: F401
import divine_db.models.workspace_prompt_override as _workspace_prompt_override  # noqa: F401
