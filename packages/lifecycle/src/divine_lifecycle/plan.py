"""确定性的后端测试计划生成器（ZERO 档，不使用 LLM）。

把已发现的端点变成真实、可追溯到源码的测试用例，沿用同一套
原型：公开探测、认证正常/非法路径、“受保护端点拒绝匿名访问”的 401，以及认证后的
CRUD。每个用例都带 ``source_ref``（"POST /api/products"），因此能追溯回支撑它的
端点 —— 不允许假测试。
"""

from __future__ import annotations

from divine_lifecycle.models import CodeSummary, Endpoint, PlanCase, PlanStep, Priority


def _slug(method: str, path: str) -> str:
    cleaned = (
        path.strip("/")
        .replace("/", "_")
        .replace(":", "")
        .replace("{", "")
        .replace("}", "")
        .replace("-", "_")
    )
    return f"{method.lower()}_{cleaned}".strip("_")


def _is_login(ep: Endpoint) -> bool:
    return ep.method == "POST" and ep.path.rstrip("/").endswith("login")


def _has_id_param(ep: Endpoint) -> bool:
    return ":" in ep.path or "{" in ep.path


def _resource(ep: Endpoint) -> str:
    parts = [p for p in ep.path.strip("/").split("/") if p and not p.startswith(":") and p != "api"]
    return parts[-1] if parts else "resource"


def _case(
    cid: str,
    title: str,
    description: str,
    category: str,
    priority: Priority,
    source_ref: str,
    steps: list[tuple[str, str]],
) -> PlanCase:
    return PlanCase(
        id=cid,
        title=title,
        description=description,
        category=category,
        priority=priority,
        source_ref=source_ref,
        steps=[PlanStep(type=t, description=d) for t, d in steps],
    )


def generate_backend_plan(summary: CodeSummary) -> list[PlanCase]:
    cases: list[PlanCase] = []
    counter = 0
    seen_unauth_resource: set[str] = set()

    def next_id() -> str:
        nonlocal counter
        counter += 1
        return f"TC{counter:03d}"

    for ep in summary.endpoints:
        ref = f"{ep.method} {ep.path}"

        # 公开探测（health / 任意公开 GET）
        if ep.method == "GET" and not ep.auth_required and "health" in ep.path:
            cases.append(
                _case(
                    next_id(),
                    f"{_slug('get', ep.path)}_returns_service_status_without_authentication",
                    f"GET {ep.path} returns 200 with a JSON status body and requires no auth.",
                    "Health",
                    Priority.HIGH,
                    ref,
                    [
                        ("action", f"Send GET {ep.path} with no Authorization header"),
                        ("assertion", "Expect HTTP 200 and a JSON object"),
                    ],
                )
            )
            continue

        # 认证：登录
        if _is_login(ep):
            cases.append(
                _case(
                    next_id(),
                    f"{_slug('post', ep.path)}_with_valid_credentials_returns_token",
                    f"POST {ep.path} with valid credentials returns 200 and a bearer token.",
                    "Auth",
                    Priority.HIGH,
                    ref,
                    [
                        ("action", f"Send POST {ep.path} with valid username/password"),
                        ("assertion", "Expect HTTP 200 and a token field in the response"),
                    ],
                )
            )
            cases.append(
                _case(
                    next_id(),
                    f"{_slug('post', ep.path)}_with_invalid_credentials_returns_401",
                    f"POST {ep.path} with wrong credentials returns 401.",
                    "Auth",
                    Priority.HIGH,
                    ref,
                    [
                        ("action", f"Send POST {ep.path} with an invalid password"),
                        ("assertion", "Expect HTTP 401"),
                    ],
                )
            )
            cases.append(
                _case(
                    next_id(),
                    f"{_slug('post', ep.path)}_with_missing_credentials_returns_validation_error",
                    f"POST {ep.path} with an empty body returns a 400/422 validation error.",
                    "Auth",
                    Priority.MEDIUM,
                    ref,
                    [
                        ("action", f"Send POST {ep.path} with an empty JSON body"),
                        ("assertion", "Expect HTTP 400/422 and a validation error body"),
                    ],
                )
            )
            continue

        # 受保护端点：每个资源只发一次匿名拒绝 + 无效 token 用例
        # （在不让计划爆炸的前提下覆盖认证反例）。
        if ep.auth_required:
            res = _resource(ep)
            if res not in seen_unauth_resource:
                seen_unauth_resource.add(res)
                anon_ep = ep
                cases.append(
                    _case(
                        next_id(),
                        f"{_slug(anon_ep.method.lower(), anon_ep.path)}_requires_authentication",
                        f"{anon_ep.method} {anon_ep.path} without a token returns 401.",
                        res.title(),
                        Priority.HIGH,
                        f"{anon_ep.method} {anon_ep.path}",
                        [
                            (
                                "action",
                                f"Send {anon_ep.method} {anon_ep.path} with no Authorization header",
                            ),
                            ("assertion", "Expect HTTP 401"),
                        ],
                    )
                )
                cases.append(
                    _case(
                        next_id(),
                        f"{_slug(anon_ep.method.lower(), anon_ep.path)}_with_invalid_token_returns_401",
                        f"{anon_ep.method} {anon_ep.path} with a malformed bearer token returns 401.",
                        res.title(),
                        Priority.MEDIUM,
                        f"{anon_ep.method} {anon_ep.path}",
                        [
                            (
                                "action",
                                f"Send {anon_ep.method} {anon_ep.path} with Authorization: Bearer <garbage>",
                            ),
                            ("assertion", "Expect HTTP 401"),
                        ],
                    )
                )

        # 按方法覆盖认证后的正常路径
        res = _resource(ep)
        category = res.title()
        if ep.method == "GET" and ep.path.rstrip("/").endswith("me"):
            cases.append(
                _case(
                    next_id(),
                    f"{_slug('get', ep.path)}_with_valid_token_returns_profile",
                    f"GET {ep.path} with a valid token returns the current user profile.",
                    "Auth",
                    Priority.HIGH,
                    ref,
                    [
                        ("action", "Log in to obtain a token"),
                        ("action", f"Send GET {ep.path} with Authorization: Bearer <token>"),
                        ("assertion", "Expect HTTP 200 and a user object"),
                    ],
                )
            )
        elif ep.method == "GET" and _has_id_param(ep):
            cases.append(
                _case(
                    next_id(),
                    f"{_slug('get', ep.path)}_with_valid_id_returns_resource",
                    f"GET {ep.path} with a valid id returns 200 and the {res} record.",
                    category,
                    Priority.MEDIUM,
                    ref,
                    [
                        ("action", "Log in and create a record to read"),
                        ("action", f"Send authenticated GET {ep.path}"),
                        ("assertion", "Expect HTTP 200 and the record body"),
                    ],
                )
            )
            cases.append(
                _case(
                    next_id(),
                    f"{_slug('get', ep.path)}_with_unknown_id_returns_404",
                    f"GET {ep.path} with a nonexistent id returns 404.",
                    category,
                    Priority.MEDIUM,
                    ref,
                    [
                        ("action", "Log in to obtain a token"),
                        (
                            "action",
                            f"Send authenticated GET {ep.path} with an id that does not exist",
                        ),
                        ("assertion", "Expect HTTP 404"),
                    ],
                )
            )
        elif ep.method == "GET":
            cases.append(
                _case(
                    next_id(),
                    f"{_slug('get', ep.path)}_with_valid_token_returns_list",
                    f"GET {ep.path} with a valid token returns 200 and a collection.",
                    category,
                    Priority.MEDIUM,
                    ref,
                    [
                        ("action", "Log in to obtain a token"),
                        ("action", f"Send authenticated GET {ep.path}"),
                        ("assertion", "Expect HTTP 200 and a JSON array/list"),
                    ],
                )
            )
        elif ep.method == "POST":
            cases.append(
                _case(
                    next_id(),
                    f"{_slug('post', ep.path)}_with_valid_data_creates_resource",
                    f"POST {ep.path} with valid data creates a {res} and returns 2xx.",
                    category,
                    Priority.HIGH,
                    ref,
                    [
                        ("action", "Log in to obtain a token"),
                        ("action", f"Send authenticated POST {ep.path} with a valid payload"),
                        ("assertion", "Expect HTTP 200/201 and the created record"),
                    ],
                )
            )
            cases.append(
                _case(
                    next_id(),
                    f"{_slug('post', ep.path)}_with_missing_required_field_returns_validation_error",
                    f"POST {ep.path} with an empty body returns a 400/422 validation error.",
                    category,
                    Priority.MEDIUM,
                    ref,
                    [
                        ("action", "Log in to obtain a token"),
                        ("action", f"Send authenticated POST {ep.path} with an empty JSON body"),
                        ("assertion", "Expect HTTP 400/422 and a validation error body"),
                    ],
                )
            )
            cases.append(
                _case(
                    next_id(),
                    f"{_slug('post', ep.path)}_with_duplicate_unique_field_returns_conflict",
                    f"POST {ep.path} twice with the same unique field returns a 409 conflict.",
                    category,
                    Priority.MEDIUM,
                    ref,
                    [
                        ("action", f"Log in and create a {res} with a unique payload"),
                        ("action", f"Send the exact same POST {ep.path} payload again"),
                        ("assertion", "Expect HTTP 409 (conflict on the unique field)"),
                    ],
                )
            )
        elif ep.method == "PUT" or ep.method == "PATCH":
            cases.append(
                _case(
                    next_id(),
                    f"{_slug(ep.method.lower(), ep.path)}_with_valid_data_updates_resource",
                    f"{ep.method} {ep.path} updates an existing {res} and returns 200.",
                    category,
                    Priority.MEDIUM,
                    ref,
                    [
                        ("action", "Log in and create a record to update"),
                        ("action", f"Send authenticated {ep.method} {ep.path} with updated fields"),
                        ("assertion", "Expect HTTP 200 and the updated record"),
                    ],
                )
            )
            cases.append(
                _case(
                    next_id(),
                    f"{_slug(ep.method.lower(), ep.path)}_with_unknown_id_returns_404",
                    f"{ep.method} {ep.path} against a nonexistent id returns 404.",
                    category,
                    Priority.MEDIUM,
                    ref,
                    [
                        ("action", "Log in to obtain a token"),
                        (
                            "action",
                            f"Send authenticated {ep.method} {ep.path} with an id that does not exist",
                        ),
                        ("assertion", "Expect HTTP 404"),
                    ],
                )
            )
        elif ep.method == "DELETE":
            cases.append(
                _case(
                    next_id(),
                    f"{_slug('delete', ep.path)}_with_valid_id_deletes_resource",
                    f"DELETE {ep.path} removes an existing {res} and returns 200.",
                    category,
                    Priority.MEDIUM,
                    ref,
                    [
                        ("action", "Log in and create a record to delete"),
                        ("action", f"Send authenticated DELETE {ep.path}"),
                        ("assertion", "Expect HTTP 200"),
                    ],
                )
            )
            cases.append(
                _case(
                    next_id(),
                    f"{_slug('delete', ep.path)}_with_unknown_id_returns_404",
                    f"DELETE {ep.path} against a nonexistent id returns 404.",
                    category,
                    Priority.MEDIUM,
                    ref,
                    [
                        ("action", "Log in to obtain a token"),
                        (
                            "action",
                            f"Send authenticated DELETE {ep.path} with an id that does not exist",
                        ),
                        ("assertion", "Expect HTTP 404"),
                    ],
                )
            )

    return cases


__all__ = ["generate_backend_plan"]
