"""M1c DoD 烟雾 E2E (计划 §Task 22)。

通过驱动针对 live docker-compose 栈的完整 create →
run → stream → assert 产物周期来闭合 M1c 运行器 + MCP 运行时的环：

1. 初始化一个工作区 + 项目 + 测试集 + 用例，其中包含五个 `playwright-mcp` 步骤，这些步骤驱动捆绑的 `e2e-nginx` 测试页面（参见 `tests/e2e/fixtures/test-page/index.html`）。
2. 使用 `POST /api/v1/runs` 入队执行。
3. 连接到 `GET /ws?token=...` 并订阅 `run:<id>`。
4. 收集服务器事件直到 `run.completed`（超时 120s）。
5. 断言事件序列 — 1 个 `run.started` + 5 个 `run.step.started` + 5 个 `run.step.completed` + 1 个 `run.completed` — 并带有最终 PASS 裁决 + `totalSteps` / `passedSteps` == 5。
6. 通过 `GET /api/v1/runs/:id/artifacts` 列出执行产物，确认至少上传了一个 `SCREENSHOT` 行，并通过 `GET /api/v1/runs/:id/artifacts/:artifact_id` 解析一个签名 URL。

整个测试集标记为 `@pytest.mark.e2e`，因此默认 `pytest -m "not e2e"` 选择器会 **跳过** 它。`.github/workflows/m1c-e2e.yml` 作业在启动 compose 栈后明确选择加入。
"""

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from httpx import AsyncClient

pytestmark = [pytest.mark.asyncio, pytest.mark.e2e]


# 总等待时间的硬上限——因为runner首次触碰页面时会冷启动Playwright而较为慷慨
# 首次触碰页面时。
_RUN_TIMEOUT_SECONDS = 120.0

# 预期的事件分布。`run.step.log`帧不会被断言（它们会交错到达且数量取决于Playwright的日志详细程度）；我们仅锁定界定执行生命周期的事件
# 到达交错的日志条目，其数量取决于Playwright的日志详细程度); 我们仅
# 固定生命周期事件，这些事件包围了执行过程。
_EXPECTED_STEPS = 5


async def test_full_run_lifecycle(
    api_client: AsyncClient,
    ws_base_url: str,
    auth_token: str,
    seeded_case: dict[str, str],
) -> None:
    """创建执行 → 工作区订阅 → 断言事件 → 断言产物循环。"""
    # Late import: httpx-ws 是一个 E2E-only 依赖，在某些情况下可能不存在。
    # plain ``pytest -m "not e2e"`` 收集。在测试中导入。
    # 身体会保持那个集合干净。
    from httpx_ws import aconnect_ws

    case_id = seeded_case["case_id"]
    project_id = seeded_case["project_id"]

    # --- 1. 入队执行 -------------------------------------------------
    resp = await api_client.post(
        "/api/v1/runs",
        json={
            "projectId": project_id,
            "name": "E2E smoke",
            "selection": [{"caseId": case_id}],
        },
    )
    assert resp.status_code == 202, resp.text
    run_id = resp.json()["id"]

    # --- 2. 通过 WebSocket 订阅执行房间并直到完成时处理事件流 ------------------
    events: list[dict[str, object]] = []
    ws_url = f"{ws_base_url}/ws?token={auth_token}"

    async def _collect() -> None:
        async with aconnect_ws(ws_url) as ws:
            await ws.send_text(json.dumps({"action": "subscribe", "topic": f"run:{run_id}"}))
            while True:
                raw = await ws.receive_text()
                frame = json.loads(raw)
                # 忽略心跳 / 确认 / 回声 — 仅断言执行事件。
                if frame.get("type") != "event":
                    continue
                events.append(frame)
                if frame.get("event") == "run.completed":
                    return

    await asyncio.wait_for(_collect(), timeout=_RUN_TIMEOUT_SECONDS)

    # --- 3. 断言事件序列 + 最终裁决 --------------------------------------
    kinds = [e.get("event") for e in events]
    assert "run.started" in kinds, kinds
    assert kinds.count("run.step.started") == _EXPECTED_STEPS, kinds
    assert kinds.count("run.step.completed") == _EXPECTED_STEPS, kinds
    assert kinds[-1] == "run.completed", kinds

    final = events[-1].get("payload")
    assert isinstance(final, dict), final
    assert final.get("status") == "PASS", final
    assert final.get("totalSteps") == _EXPECTED_STEPS, final
    assert final.get("passedSteps") == _EXPECTED_STEPS, final

    # --- 4. 产物上传 + 签名 URL 解析 ---------------------------------------
    arts_resp = await api_client.get(f"/api/v1/runs/{run_id}/artifacts")
    assert arts_resp.status_code == 200, arts_resp.text
    artifacts = arts_resp.json()
    screenshots = [a for a in artifacts if a.get("kind") == "SCREENSHOT"]
    assert screenshots, f"expected at least one SCREENSHOT artifact, got {artifacts}"

    signed_resp = await api_client.get(f"/api/v1/runs/{run_id}/artifacts/{screenshots[0]['id']}")
    assert signed_resp.status_code == 200, signed_resp.text
    signed_url = signed_resp.json().get("url")
    assert isinstance(signed_url, str), signed_url
    assert signed_url.startswith(("http://", "https://", "/api/v1/")), signed_url

    # --- 5. 通过签名 URL / 流媒体网关验证产物可达性 ----------------------
    raw_resp = await api_client.get(signed_url)
    assert raw_resp.status_code == 200, raw_resp.text
    assert len(raw_resp.content) > 0
