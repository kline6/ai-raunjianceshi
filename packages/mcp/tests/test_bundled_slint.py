"""内置 slint-mcp 服务商 —— 无需 Slint 应用的契约检查。

驱动真实应用由桌面套件覆盖；这里关心的是：该服务商已接入内置
注册表、通告的工具目录与其内置规格承诺的完全一致，以及在
尚未启动任何东西之前运行步骤时，给出可理解的
失败。

"""

from __future__ import annotations

import pytest
from divine_mcp.bundled.in_process_runtime import get_bundled_builder
from divine_mcp.bundled.slint import PROVIDER_NAME, build_slint_server
from divine_mcp.models import McpProviderConfig, McpTransport
from divine_mcp.providers.builtin_specs import BUILTIN_SPECS


def _config() -> McpProviderConfig:
    return McpProviderConfig(
        id="builtin:slint-mcp",
        workspace_id="_builtin_",
        name=PROVIDER_NAME,
        kind="desktop",
        transport=McpTransport.IN_PROCESS,
        endpoint="in-process://slint",
    )


def test_provider_resolves_through_the_bundled_registry() -> None:
    """惰性导入入口让运行时能找到我们，而无需让
    bundled 包急切导入每个服务商。"""
    assert get_bundled_builder(PROVIDER_NAME) is not None


@pytest.mark.asyncio
async def test_tool_catalog_matches_the_builtin_spec() -> None:
    """通告的工具与规格的 `config_json` 不得漂移 ——
    路由与文档都是以规格为准写的。"""
    spec = next(s for s in BUILTIN_SPECS if s.name == PROVIDER_NAME)
    advertised = {t.name for t in await build_slint_server(_config()).list_tools()}
    assert advertised == set(spec.config_json["tools"])


@pytest.mark.asyncio
async def test_tools_before_launch_say_so() -> None:
    """忘了 `slint.launch` 的步骤应当点名缺失的那一步，
    而不是在 HTTP 客户端深处失败。"""
    server = build_slint_server(_config())
    with pytest.raises(AssertionError, match=r"slint\.launch"):
        await server.call_tool("slint.click", {"id": "Some::thing"})


@pytest.mark.asyncio
async def test_missing_selector_is_reported_as_such() -> None:
    server = build_slint_server(_config())
    with pytest.raises(AssertionError, match="no element given"):
        await server.call_tool("slint.click", {})


@pytest.mark.asyncio
async def test_selector_accepts_id_label_and_index() -> None:
    """id 是组件作用域的，所以步骤必须能按用户看到的标签
    消歧，做不到时再按位置。"""
    from divine_mcp.bundled.slint import _selector

    assert _selector({"id": "A::b"}) == ("A::b", None, 0)
    assert _selector({"label": "New Query"}) == (None, "New Query", 0)
    assert _selector({"id": "A::b", "label": "Save", "index": 2}) == ("A::b", "Save", 2)


@pytest.mark.asyncio
async def test_drag_without_a_destination_says_which_arguments_it_wants() -> None:
    """拖拽要指定两个对象。少写第二个是编写错误，
    值得明确说明，而不是抛坐标运算的堆栈。"""
    server = build_slint_server(_config())
    with pytest.raises(AssertionError, match="no drag destination"):
        await server.call_tool("slint.drag", {"id": "Grid::cell"})


@pytest.mark.asyncio
async def test_drag_reports_the_missing_launch_before_the_destination() -> None:
    """两端都指定之后，离线没有可校验的东西了，
    所以失败必须是真正阻塞的那一个：没有应用在运行。"""
    server = build_slint_server(_config())
    with pytest.raises(AssertionError, match=r"slint\.launch"):
        await server.call_tool("slint.drag", {"id": "Grid::cell", "to_id": "Grid::other"})


@pytest.mark.asyncio
async def test_accessibility_action_requires_an_action() -> None:
    server = build_slint_server(_config())
    with pytest.raises(AssertionError, match="`action` is required"):
        await server.call_tool("slint.accessibility_action", {"id": "Btn::ta"})


@pytest.mark.asyncio
async def test_element_tree_needs_no_selector_but_needs_an_app() -> None:
    """它正是你还不知道 id 时会去用的工具，所以它不该
    要求传 id —— 但启动前它确实也没有东西可读。"""
    server = build_slint_server(_config())
    with pytest.raises(AssertionError, match=r"slint\.launch"):
        await server.call_tool("slint.element_tree", {})


@pytest.mark.asyncio
async def test_recording_tools_need_no_selector_but_need_an_app() -> None:
    """录制是步骤毫无动静、你分不清应用是否根本没收到时要用的工具
    —— 所以它不指向任何元素，启动之前它只能说
    没有应用。"""
    server = build_slint_server(_config())
    for tool in ("slint.start_recording", "slint.stop_recording"):
        with pytest.raises(AssertionError, match=r"slint\.launch"):
            await server.call_tool(tool, {})


@pytest.mark.asyncio
async def test_assert_property_wants_a_path() -> None:
    """路径就是这个工具的全部意义；没有它就没有可比的东西，
    直接说明比连到应用再去发现要强。"""
    server = build_slint_server(_config())
    with pytest.raises(AssertionError, match="`path` is required"):
        await server.call_tool("slint.assert_property", {"id": "Grid::cell", "equals": 1})


def test_property_values_compare_as_text() -> None:
    """步骤里写的是 `equals: 263`；应用可能报 263、263.0 或 "263"。"""
    from divine_mcp.bundled.slint import _as_text

    assert _as_text(263) == _as_text(263.0) == _as_text("263") == "263"
    assert _as_text(True) == "true"
    assert _as_text(1.5) == "1.5"


@pytest.mark.asyncio
async def test_launch_without_a_command_is_rejected() -> None:
    server = build_slint_server(_config())
    with pytest.raises(AssertionError, match=r"`command` is required"):
        await server.call_tool("slint.launch", {})


@pytest.mark.asyncio
async def test_aclose_is_safe_before_launch() -> None:
    """无论步骤是否曾启动过任何东西，会话拆除都会执行。"""
    await build_slint_server(_config()).aclose()


@pytest.mark.asyncio
async def test_video_tools_report_the_missing_half_of_the_pair() -> None:
    """录制是两次调用。单独使用时，每一半都应点名另一半，
    而不是在空帧或游离的后台任务上失败。"""
    server = build_slint_server(_config())
    with pytest.raises(AssertionError, match=r"slint\.start_video"):
        await server.call_tool("slint.stop_video", {})


def test_a_video_blob_becomes_a_video_artifact() -> None:
    """内嵌资源是工具交回非图片文件的唯一途径；
    按 mime 映射，执行才有东西可播。"""
    import base64 as _base64
    from types import SimpleNamespace

    from divine_mcp.client import _resource_artifact

    resource = SimpleNamespace(
        blob=_base64.b64encode(b"\x00\x01mp4").decode(),
        mimeType="video/mp4",
        uri="slint://window/recording.mp4",
    )
    artifact = _resource_artifact(resource, 0)
    assert artifact is not None
    assert artifact.kind == "VIDEO"
    assert artifact.filename == "recording.mp4"
    assert artifact.bytes_ == b"\x00\x01mp4"

    assert _resource_artifact(SimpleNamespace(text="not a blob"), 0) is None
