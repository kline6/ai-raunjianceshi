"""``divine.config.json`` —— 生命周期的入口配置。

对应 *Testing Configuration* 界面（模式 / 范围 / 认证 /
本地服务端口 / PRD），并补上托管服务通常不暴露的两个部分：显式的
**服务启动命令**（由 Divine 拉起目标）和显式的**就绪探测**。
文件是纯 JSON，非 Python 用户也能编写。本模块把它解析成带合理默认值与清晰
校验错误的类型化 dataclass。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from divine_lifecycle.models import Mode, TestLevel


class ConfigError(ValueError):
    """``divine.config.json`` 缺少必填字段时抛出。"""


@dataclass
class AuthConfig:
    type: str = "none"  # 取值：none | bearer | basic
    login_path: str = "/api/auth/login"
    username: str = ""
    password: str = ""
    token_field: str = "token"  # 登录响应中承载 bearer token 的 JSON 字段
    username_field: str = "email"  # 用户名/邮箱在请求体中的键名
    password_field: str = "password"  # 密码在请求体中的键名


@dataclass
class ServerConfig:
    autostart: bool = True
    start_command: str = ""  # 例如 "npm run dev"；为空且 autostart=True 会报错
    cwd: str = "."  # 相对于 project_path
    ready_timeout_sec: int = 60
    ready_log_pattern: str = ""  # 可选的 stdout 子串/正则，命中即视为就绪
    env: dict[str, str] = field(default_factory=dict)
    stop_grace_sec: int = 5


@dataclass
class DependencyConfig:
    """主目标之前需要先起的配套服务（例如前端运行做登录/调 API 所依赖的后端）。
    启动/就绪等待使用有界并发；结果按配置顺序处理，运行结束后统一拆除。"""

    name: str
    start_command: str
    cwd: Path  # 绝对路径
    base_url: str
    ready_path: str
    port: int
    ready_timeout_sec: int = 60
    ready_log_pattern: str = ""
    env: dict[str, str] = field(default_factory=dict)
    stop_grace_sec: int = 5

    @property
    def ready_url(self) -> str:
        return self.base_url.rstrip("/") + "/" + self.ready_path.lstrip("/")


@dataclass
class PublishConfig:
    """把生命周期结果发布到运行中的 Divine（方案 A / REST ingest）。"""

    enabled: bool = False
    api_url: str = "http://localhost:4000"
    token: str = ""
    workspace_id: str = ""
    project_id: str = ""
    suite_name: str = ""
    # 显式 recreate 选项：当配置的 projectId 已不存在
    # 且自动修复也找不到匹配时，仅当此项开启才会新建项目
    # （配置键 ``recreateProject``/``resetProjectBinding``、环境变量
    # DIVINE_RECREATE_PROJECT=1，或 MCP 工具参数 ``recreate_project``）。
    recreate: bool = False


@dataclass
class TestingConfig:
    approach: str = "auto"
    level: TestLevel = TestLevel.E2E
    framework: str = ""
    command: list[str] = field(default_factory=list)
    coverage_file: str = ""


@dataclass
class Config:
    mode: Mode
    project_name: str
    project_path: Path  # 绝对路径，已解析
    base_url: str  # 例如 http://localhost:4000
    api_base_path: str = "/api"  # 仅后端
    ready_path: str = ""  # 就绪探测路径；默认值按 mode 推导
    port: int = 0  # 为 0 时从 base_url 推导
    scope: str = "codebase"  # 取值：codebase | diff
    # 测试发现来源：
    # repo    — 静态源码分析（需要项目检出）
    # openapi — 拉取/读取 OpenAPI 规约（无需仓库；后端）
    # postman — 读取 Postman v2 collection（无需仓库；后端）
    # crawl   — 实时 DOM 爬取（无需仓库；前端）
    analysis_source: str = "repo"
    openapi_url: str = ""  # openapi.json 的路径/URL（analysis_source=openapi）
    openapi_file: str = ""  # 本地 OpenAPI 文件（相对配置文件）
    postman_file: str = ""  # 本地 Postman v2 collection（相对配置文件）
    auth: AuthConfig = field(default_factory=AuthConfig)
    server: ServerConfig = field(default_factory=ServerConfig)
    dependencies: list[DependencyConfig] = field(default_factory=list)
    test_ids: list[str] = field(default_factory=list)  # 空 = 全部
    additional_instruction: str = ""
    enrich: bool = False  # LLM 增强（可达时经 Divine LLM 代理调用真实提供方）
    # 黑盒 DOM 引擎（"ui" 段）—— 无需仓库，直接按 URL 测前端
    # + 凭证。解析为 divine_lifecycle.blackbox.models.BlackboxUiConfig；
    # 此处保持为 `object`，使只用标准库的核心不发生导入顺序耦合。
    ui: object | None = None
    # 上传的产品规约（markdown，PRD 上传流程）。设置且
    # LLM 桥可达时，计划在基线之上由 PRD 驱动。
    prd_file: str = ""
    # 前端代码生成策略：
    # auto          — 先走确定性原型；无原型可覆盖的用例
    # 由 LLM 编写测试体（需要 LLM 代理）。
    # llm           — 所有前端测试体都由 LLM 编写（LLM 优先；
    # 适配任意应用，不要求 data-testid 约定）。
    # deterministic — 只用原型（ZERO 基线；未知用例显式失败）。
    codegen: str = "auto"
    publish: PublishConfig = field(default_factory=PublishConfig)
    testing: TestingConfig = field(default_factory=TestingConfig)
    output_dir: Path = field(default_factory=lambda: Path("divine-output"))
    config_path: Path = field(default_factory=lambda: Path("divine.config.json"))

    @property
    def api_url(self) -> str:
        """包含 api 前缀的基础 URL（后端），例如 .../api。"""
        return self.base_url.rstrip("/") + "/" + self.api_base_path.strip("/")


def _require(data: dict[str, object], key: str) -> object:
    if key not in data:
        raise ConfigError(f"divine.config.json: missing required key '{key}'")
    return data[key]


def _port_from_url(url: str) -> int:
    tail = url.rsplit(":", 1)[-1]
    digits = "".join(ch for ch in tail if ch.isdigit())
    return int(digits) if digits else (443 if url.startswith("https") else 80)


def _string_dict(value: object) -> dict[str, str]:
    if not isinstance(value, dict):
        return {}
    return {str(key): str(item) for key, item in value.items()}


def load_config(path: str | Path) -> Config:
    """加载并校验 ``divine.config.json``，得到 :class:`Config`。"""
    cfg_path = Path(path).expanduser().resolve()
    if not cfg_path.is_file():
        raise ConfigError(f"config not found: {cfg_path}")
    raw = json.loads(cfg_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ConfigError("divine.config.json must be a JSON object")

    mode = Mode(str(_require(raw, "mode")).lower())
    base_dir = cfg_path.parent

    analysis_source = str(raw.get("analysisSource", "repo")).lower()
    ui_raw = raw.get("ui")
    ui_cfg = None
    if isinstance(ui_raw, dict):
        from divine_lifecycle.blackbox.models import BlackboxUiConfig

        ui_cfg = BlackboxUiConfig.from_raw(ui_raw)
        # 前端运行时，"ui.mode: blackbox" 段本身就是分析来源，
        # 除非配置显式指定了别的来源。
        if mode is Mode.FRONTEND and "analysisSource" not in raw and ui_cfg.mode == "blackbox":
            analysis_source = "blackbox"
    openapi_url = str(raw.get("openapiUrl", ""))
    openapi_file = str(raw.get("openapiFile", ""))
    postman_file = str(raw.get("postmanFile", ""))

    # repo 模式需要检出；无仓库模式不需要（发现来自
    # 实时服务 / 规约），因此此时 projectPath 变为可选。
    project_path_raw = str(raw.get("projectPath", "."))
    project_path = (base_dir / project_path_raw).resolve()
    if analysis_source == "repo" and not project_path.is_dir():
        raise ConfigError(f"projectPath does not exist: {project_path}")

    # 硬性规则：没有仓库的后端必须提供 API 契约 ——
    # OpenAPI 或 Postman collection。仅靠 URL 的黑盒不足以
    # 生成可靠的后端测试。
    if (
        mode is Mode.BACKEND
        and analysis_source != "repo"
        and not (openapi_url or openapi_file or postman_file)
    ):
        raise ConfigError(
            "no-repo backend requires an API contract: set one of "
            "'openapiUrl', 'openapiFile', or 'postmanFile'"
        )

    if "baseUrl" not in raw and ui_cfg is not None and ui_cfg.target_url:
        raw = {**raw, "baseUrl": ui_cfg.target_url}
    base_url = str(_require(raw, "baseUrl")).rstrip("/")
    if ui_cfg is not None and not ui_cfg.target_url:
        ui_cfg.target_url = base_url

    auth_raw = raw.get("auth", {})
    auth = AuthConfig()
    if isinstance(auth_raw, dict):
        auth = AuthConfig(
            type=str(auth_raw.get("type", "none")),
            login_path=str(auth_raw.get("loginPath", auth.login_path)),
            username=str(auth_raw.get("username", "")),
            password=str(auth_raw.get("password", "")),
            token_field=str(auth_raw.get("tokenField", auth.token_field)),
            username_field=str(auth_raw.get("usernameField", "email")),
            password_field=str(auth_raw.get("passwordField", "password")),
        )

    server_raw = raw.get("server", {})
    server = ServerConfig()
    if isinstance(server_raw, dict):
        env_raw = server_raw.get("env", {})
        env: dict[str, str] = {}
        if isinstance(env_raw, dict):
            env = {str(k): str(v) for k, v in env_raw.items()}
        server = ServerConfig(
            autostart=bool(server_raw.get("autostart", True)),
            start_command=str(server_raw.get("startCommand", "")),
            cwd=str(server_raw.get("cwd", ".")),
            ready_timeout_sec=int(server_raw.get("readyTimeoutSec", 60)),
            ready_log_pattern=str(server_raw.get("readyLogPattern", "")),
            env=env,
            stop_grace_sec=int(server_raw.get("stopGraceSec", 5)),
        )
    if server.autostart and not server.start_command:
        raise ConfigError(
            "server.autostart is true but server.startCommand is empty — "
            "set a start command (e.g. 'npm run dev') or autostart=false"
        )

    dependencies: list[DependencyConfig] = []
    deps_raw = raw.get("dependencies", [])
    if isinstance(deps_raw, list):
        for entry in deps_raw:
            if not isinstance(entry, dict):
                continue
            dep_cmd = str(entry.get("startCommand", ""))
            if not dep_cmd:
                raise ConfigError("dependencies[].startCommand is required")
            dep_base = str(entry.get("baseUrl", "")).rstrip("/")
            if not dep_base:
                raise ConfigError("dependencies[].baseUrl is required")
            dep_cwd = (base_dir / str(entry.get("cwd", "."))).resolve()
            dep_env_raw = entry.get("env", {})
            dep_env = _string_dict(dep_env_raw)
            dependencies.append(
                DependencyConfig(
                    name=str(entry.get("name", dep_cwd.name)),
                    start_command=dep_cmd,
                    cwd=dep_cwd,
                    base_url=dep_base,
                    ready_path=str(entry.get("readyPath", "/")),
                    port=int(entry.get("port", 0) or 0) or _port_from_url(dep_base),
                    ready_timeout_sec=int(entry.get("readyTimeoutSec", 60)),
                    ready_log_pattern=str(entry.get("readyLogPattern", "")),
                    env=dep_env,
                    stop_grace_sec=int(entry.get("stopGraceSec", 5)),
                )
            )

    publish = PublishConfig()
    pub_raw = raw.get("publish", {})
    if isinstance(pub_raw, dict):
        import os

        publish = PublishConfig(
            enabled=bool(pub_raw.get("enabled", False)),
            api_url=str(pub_raw.get("apiUrl", "http://localhost:4000")).rstrip("/"),
            token=str(pub_raw.get("token", "")),
            workspace_id=str(pub_raw.get("workspaceId", "")),
            project_id=str(pub_raw.get("projectId", "")),
            suite_name=str(pub_raw.get("suiteName", "")),
            recreate=bool(
                pub_raw.get("recreateProject", False)
                or pub_raw.get("resetProjectBinding", False)
                or os.environ.get("DIVINE_RECREATE_PROJECT", "") in ("1", "true")
            ),
        )

    testing = TestingConfig()
    testing_raw = raw.get("testing", {})
    if isinstance(testing_raw, dict):
        approach = str(testing_raw.get("approach", "auto")).lower()
        if approach not in {"auto", "black-box", "gray-box", "white-box"}:
            raise ConfigError("testing.approach must be auto, black-box, gray-box, or white-box")
        level_raw = str(testing_raw.get("level", "E2E")).upper()
        try:
            level = TestLevel(level_raw)
        except ValueError as exc:
            raise ConfigError(
                "testing.level must be UNIT, COMPONENT, INTEGRATION, SYSTEM, or E2E"
            ) from exc
        command_raw = testing_raw.get("command", [])
        if isinstance(command_raw, str):
            raise ConfigError("testing.command must be a JSON string array")
        command = [str(part) for part in command_raw] if isinstance(command_raw, list) else []
        testing = TestingConfig(
            approach=approach,
            level=level,
            framework=str(testing_raw.get("framework", "")),
            command=command,
            coverage_file=str(testing_raw.get("coverageFile", "")),
        )

    ids_raw = raw.get("testIds", [])
    test_ids = [str(x) for x in ids_raw] if isinstance(ids_raw, list) else []

    ready_path = str(raw.get("readyPath", ""))
    if not ready_path:
        ready_path = "/api/health" if mode is Mode.BACKEND else "/"

    output_raw = str(raw.get("output", "divine-output"))
    output_dir = (base_dir / output_raw).resolve()

    port_raw = int(raw.get("port", 0) or 0)
    port = port_raw or _port_from_url(base_url)

    return Config(
        mode=mode,
        project_name=str(raw.get("projectName", project_path.name)),
        project_path=project_path,
        base_url=base_url,
        api_base_path=str(raw.get("apiBasePath", "/api")),
        ready_path=ready_path,
        port=port,
        scope=str(raw.get("scope", "codebase")),
        analysis_source=analysis_source,
        openapi_url=openapi_url,
        openapi_file=str((base_dir / openapi_file).resolve()) if openapi_file else "",
        postman_file=str((base_dir / postman_file).resolve()) if postman_file else "",
        auth=auth,
        server=server,
        dependencies=dependencies,
        test_ids=test_ids,
        additional_instruction=str(raw.get("additionalInstruction", "")),
        enrich=bool(raw.get("enrich", False)),
        ui=ui_cfg,
        prd_file=str((base_dir / str(raw["prdFile"])).resolve()) if raw.get("prdFile") else "",
        codegen=str(raw.get("codegen", "auto")).lower(),
        publish=publish,
        testing=testing,
        output_dir=output_dir,
        config_path=cfg_path,
    )
