"""用于实时录制会话的有头（headed）Playwright 浏览器启动器。

直接在桌面上拉起原生 Chromium/Chrome 浏览器窗口
（绕开反向代理限制、CORS 与 CSP），并通过 CDP 把
Divine 录制代理脚本注入每个 frame/tab。
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

log = logging.getLogger(__name__)


def is_display_available() -> bool:
    """若存在可用的图形桌面环境则返回 True。"""
    if os.environ.get("CI") == "true" and os.environ.get("DIVINE_FORCE_HEADED") != "true":
        return False
    if sys.platform == "darwin" or sys.platform == "win32":
        return True
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


@dataclass
class HeadedSessionHandle:
    session_id: str
    task: asyncio.Task[None]
    close_event: asyncio.Event
    page: Any = None


_ACTIVE_HEADED_SESSIONS: dict[str, HeadedSessionHandle] = {}
_HUD_FINISHED_SESSIONS: set[str] = set()


def get_headed_session_page(session_id: str) -> Any | None:
    """若存在且有头会话处于打开状态，返回其活跃的 Playwright Page。"""
    handle = _ACTIVE_HEADED_SESSIONS.get(session_id)
    if handle is not None and handle.page is not None:
        try:
            if not handle.page.is_closed():
                return handle.page
        except Exception:
            return None
    return None


def was_hud_finished(session_id: str) -> bool:
    """若会话是通过 HUD 的 Finalize 按钮结束的则返回 True。"""
    return session_id in _HUD_FINISHED_SESSIONS


def mark_hud_finished(session_id: str, finished: bool = True) -> None:
    """记录或清除「会话是否通过 HUD 结束」的标记。"""
    if finished:
        _HUD_FINISHED_SESSIONS.add(session_id)
    else:
        _HUD_FINISHED_SESSIONS.discard(session_id)


def _resolve_agent_script() -> str:
    """在 apps/web/public 或回退位置查找 recorder_agent.js。"""
    candidates = [
        Path(__file__).resolve().parents[5] / "apps" / "web" / "public" / "recorder_agent.js",
        Path.cwd() / "apps" / "web" / "public" / "recorder_agent.js",
    ]
    for p in candidates:
        if p.is_file():
            return p.read_text(encoding="utf-8")
    return "// Divine recorder agent"


def _save_upload_fixture(data: dict[str, Any], workspace_id: str | None) -> None:
    import base64
    import os
    from pathlib import Path

    fixture_dir = Path("fixtures") / (workspace_id or "default")
    fixture_dir.mkdir(parents=True, exist_ok=True)

    files_list = data.get("files")
    saved_paths: list[str] = []

    if isinstance(files_list, list) and files_list:
        for item in files_list:
            if not isinstance(item, dict):
                continue
            orig_name = str(item.get("file_name") or "sample.txt")
            safe_name = os.path.basename(orig_name).replace("..", "") or "sample.txt"
            file_data = item.get("base64")
            target_path = fixture_dir / safe_name
            if file_data and isinstance(file_data, str):
                try:
                    if "," in file_data:
                        file_data = file_data.split(",", 1)[1]
                    raw_bytes = base64.b64decode(file_data)
                    target_path.write_bytes(raw_bytes)
                except Exception as save_err:
                    log.warning("Failed to write uploaded fixture %s: %s", safe_name, save_err)
            saved_paths.append(str(target_path))
        if saved_paths:
            data["fixture_paths"] = saved_paths
            data["fixture_path"] = saved_paths[0]
            return

    # 单文件回退
    file_data = data.get("base64")
    orig_name = str(data.get("file_name") or "sample.txt")
    safe_name = os.path.basename(orig_name).replace("..", "") or "sample.txt"
    target_path = fixture_dir / safe_name
    if file_data and isinstance(file_data, str):
        try:
            if "," in file_data:
                file_data = file_data.split(",", 1)[1]
            raw_bytes = base64.b64decode(file_data)
            target_path.write_bytes(raw_bytes)
            data["fixture_path"] = str(target_path)
            data["fixture_paths"] = [str(target_path)]
        except Exception as save_err:
            log.warning("Failed to write uploaded fixture: %s", save_err)


async def _run_headed_browser_loop(
    session_id: str,
    start_url: str,
    api_url: str,
    workspace_id: str,
    agent_script: str,
    close_event: asyncio.Event,
    on_event: Any = None,
) -> None:
    browser = None
    context = None
    playwright_cm = None
    storage_path = Path(tempfile.gettempdir()) / f"divine_storage_{session_id}.json"
    try:
        try:
            from playwright.async_api import async_playwright
        except ImportError as err:
            log.error(
                "Playwright is not installed in the active Python environment. "
                "Headed browser recording requires playwright (`uv pip install playwright`): %s",
                err,
            )
            return

        bootstrap_js = f"""
    window.__DIVINE_SESSION_ID__ = "{session_id}";
    window.__DIVINE_WORKSPACE_ID__ = "{workspace_id}";
    window.__DIVINE_API_URL__ = "{api_url}";
    window.__DIVINE_HEADED_MODE__ = true;
    """

        playwright_cm = async_playwright()
        p = await playwright_cm.start()

        launch_kwargs: dict[str, Any] = {
            "headless": False,
            "args": [
                "--disable-blink-features=AutomationControlled",
                "--no-default-browser-check",
                "--no-first-run",
                "--disable-web-security",
                "--allow-running-insecure-content",
                "--disable-features=IsolateOrigins,site-per-process,BlockInsecurePrivateNetworkRequests",
            ],
        }

        # 先试系统 Google Chrome（最快、用户熟悉），回退到 Playwright 自带的 Chromium
        try:
            browser = await p.chromium.launch(channel="chrome", **launch_kwargs)
        except Exception as chrome_err:
            log.debug(
                "Could not launch system Chrome, falling back to bundled Chromium: %s", chrome_err
            )
            browser = await p.chromium.launch(**launch_kwargs)

        context_kwargs: dict[str, Any] = {"viewport": {"width": 1280, "height": 850}}
        if storage_path.is_file():
            try:
                context_kwargs["storage_state"] = str(storage_path)
                log.info("Restoring storage_state from %s for session %s", storage_path, session_id)
            except Exception as e:
                log.debug("Could not use storage_state: %s", e)

        context = await browser.new_context(**context_kwargs)
        page = None

        # 暴露直连 CDP 的原生桥做事件流（绕过 CORS/CSP/混合内容限制）
        async def _native_on_event(raw_data: Any) -> dict[str, Any]:
            try:
                import json

                import httpx

                if isinstance(raw_data, str):
                    evt = json.loads(raw_data)
                elif isinstance(raw_data, dict):
                    evt = raw_data
                else:
                    return {"ok": False, "error": "invalid payload"}

                if on_event is not None:
                    res = on_event(evt)
                    if asyncio.iscoroutine(res):
                        await res
                    return {"ok": True}

                async with httpx.AsyncClient(timeout=10.0) as client:
                    headers = {"Content-Type": "application/json"}
                    if workspace_id:
                        headers["X-Workspace-Id"] = workspace_id

                    if evt.get("action") == "get_events":
                        target_url = f"{api_url.rstrip('/')}/generators/recorder/sessions/{session_id}/events"
                        params = {"workspaceId": workspace_id} if workspace_id else {}
                        res = await client.get(target_url, headers=headers, params=params)
                        if res.is_success:
                            return cast("dict[str, Any]", res.json())
                        return {"ok": False, "status": res.status_code}

                    if evt.get("action") == "sync_events":
                        target_url = (
                            f"{api_url.rstrip('/')}/generators/recorder/sessions/{session_id}/sync"
                        )
                        params = {"workspaceId": workspace_id} if workspace_id else {}
                        sync_payload = evt.get("events", [])
                        res = await client.put(
                            target_url,
                            json={"events": sync_payload},
                            headers=headers,
                            params=params,
                        )
                        if res.is_success:
                            return cast("dict[str, Any]", res.json())
                        return {"ok": False, "status": res.status_code}

                    if evt.get("action") in ("close_browser", "finish_recording"):
                        if (
                            evt.get("reason") == "hud_finalize"
                            or evt.get("action") == "finish_recording"
                        ):
                            mark_hud_finished(session_id, True)
                        if evt.get("events") and isinstance(evt["events"], list):
                            with contextlib.suppress(Exception):
                                target_url = f"{api_url.rstrip('/')}/generators/recorder/sessions/{session_id}/sync"
                                params = {"workspaceId": workspace_id} if workspace_id else {}
                                res = await client.put(
                                    target_url,
                                    json={"events": evt["events"]},
                                    headers=headers,
                                    params=params,
                                )
                                if not res.is_success:
                                    log.warning(
                                        "Finish recording events sync returned %s: %s",
                                        res.status_code,
                                        res.text,
                                    )
                        if context is not None:
                            with contextlib.suppress(Exception):
                                await context.storage_state(path=str(storage_path))
                        close_event.set()
                        return {"ok": True, "closed": True}

                    if evt.get("action") == "finalize":
                        mark_hud_finished(session_id, True)
                        target_url = f"{api_url.rstrip('/')}/generators/recorder/sessions/{session_id}/finalize"
                        params = {"workspaceId": workspace_id} if workspace_id else {}
                        res = await client.post(target_url, json={}, headers=headers, params=params)
                        if res.is_success:
                            with contextlib.suppress(Exception):
                                if storage_path.is_file():
                                    storage_path.unlink(missing_ok=True)
                            close_event.set()
                            return {"ok": True, "finalized": True}
                        log.warning("Native finalize returned %s: %s", res.status_code, res.text)
                        return {"ok": False, "status": res.status_code}

                    if evt.get("kind") == "upload" and isinstance(evt.get("data"), dict):
                        _save_upload_fixture(evt["data"], workspace_id)

                    if page is not None and not page.is_closed():
                        with contextlib.suppress(Exception):
                            if evt.get("frame_selector") or evt.get("kind") in (
                                "click",
                                "type",
                                "select",
                                "upload",
                                "assert",
                                "navigate",
                            ):
                                await page.main_frame.evaluate(
                                    "evt => window.__divine_on_iframe_event__ && window.__divine_on_iframe_event__(evt)",
                                    evt,
                                )

                    target_url = (
                        f"{api_url.rstrip('/')}/generators/recorder/sessions/{session_id}/events"
                    )
                    params = {"workspaceId": workspace_id} if workspace_id else {}
                    res = await client.post(target_url, json=evt, headers=headers, params=params)
                    if res.is_success:
                        payload = res.json()
                        return payload if isinstance(payload, dict) else {"ok": True}
                    log.warning("Native event forward returned %s: %s", res.status_code, res.text)
                    return {"ok": False, "status": res.status_code}
            except Exception as exc:
                log.error("Failed to forward native recorder event: %s", exc, exc_info=True)
                return {"ok": False, "error": str(exc)}

        await context.expose_function("__divine_native_post_event__", _native_on_event)

        # 把引导脚本与录制代理注入所有文档/frame
        await context.add_init_script(bootstrap_js)
        await context.add_init_script(agent_script)

        page = await context.new_page()
        handle = _ACTIVE_HEADED_SESSIONS.get(session_id)
        if handle is not None:
            handle.page = page

        # 处理用户手动关闭浏览器窗口的情况（仅当所有标签页都关闭时）
        def _on_page_close(_p: object) -> None:
            open_pages = [p for p in context.pages if not p.is_closed()]
            if not open_pages and not close_event.is_set():
                close_event.set()

        def _on_browser_disconnected(_b: object) -> None:
            if not close_event.is_set():
                close_event.set()

        def _on_new_page(new_p: Any) -> None:
            new_p.on("close", _on_page_close)

        page.on("close", _on_page_close)
        context.on("page", _on_new_page)
        browser.on("disconnected", _on_browser_disconnected)

        try:
            await page.goto(start_url, timeout=45000, wait_until="domcontentloaded")
        except Exception as nav_err:
            log.warning(
                "Headed browser initial navigation to %s encountered error: %s", start_url, nav_err
            )

        # 等待 finalize / cancel / close 事件被触发
        await close_event.wait()
    except asyncio.CancelledError:
        log.info("Headed browser task for session %s cancelled", session_id)
    except Exception as exc:
        log.error("Headed browser session %s error: %s", session_id, exc, exc_info=True)
    finally:
        if context is not None:
            with contextlib.suppress(Exception):
                await context.storage_state(path=str(storage_path))
        if storage_path.is_file():
            with contextlib.suppress(Exception):
                import json

                import httpx

                st_data = json.loads(storage_path.read_text(encoding="utf-8"))
                for origin in st_data.get("origins", []):
                    for entry in origin.get("localStorage", []):
                        if entry.get("name") == "__divine_captured_steps__":
                            steps = json.loads(entry.get("value", "[]"))
                            if isinstance(steps, list) and steps:
                                async with httpx.AsyncClient(timeout=5.0) as client:
                                    target_url = f"{api_url.rstrip('/')}/generators/recorder/sessions/{session_id}/sync"
                                    params = {"workspaceId": workspace_id} if workspace_id else {}
                                    headers = {"Content-Type": "application/json"}
                                    if workspace_id:
                                        headers["X-Workspace-Id"] = workspace_id
                                    await client.put(
                                        target_url,
                                        json={"events": steps},
                                        headers=headers,
                                        params=params,
                                    )
                            break
        if browser is not None:
            with contextlib.suppress(Exception):
                await browser.close()
        if playwright_cm is not None:
            with contextlib.suppress(Exception):
                await playwright_cm.__aexit__(None, None, None)
        _ACTIVE_HEADED_SESSIONS.pop(session_id, None)
        log.info("Headed browser session %s cleanly terminated", session_id)


async def launch_headed_browser(
    session_id: str,
    start_url: str,
    api_url: str,
    workspace_id: str = "",
    agent_script: str | None = None,
    on_event: Any = None,
) -> bool:
    """在后台任务中为会话启动一个带界面的浏览器。

    成功拉起返回 True，显示环境不可用返回 False。
    """
    if not is_display_available():
        log.info("Display is not available; headed browser launch skipped")
        return False

    try:
        import playwright  # noqa: F401
    except ImportError:
        log.error(
            "Playwright is not installed in the active Python environment. "
            "Cannot launch headed browser session %s (`uv pip install playwright`)",
            session_id,
        )
        return False

    # 先关闭该会话已有的实例（保留 storage state）
    await close_headed_browser(session_id, cleanup_storage=False)
    mark_hud_finished(session_id, False)

    script = agent_script or _resolve_agent_script()
    close_event = asyncio.Event()

    task = asyncio.create_task(
        _run_headed_browser_loop(
            session_id=session_id,
            start_url=start_url,
            api_url=api_url,
            workspace_id=workspace_id,
            agent_script=script,
            close_event=close_event,
            on_event=on_event,
        ),
        name=f"headed_browser:{session_id}",
    )

    _ACTIVE_HEADED_SESSIONS[session_id] = HeadedSessionHandle(
        session_id=session_id,
        task=task,
        close_event=close_event,
    )
    return True


async def close_headed_browser(session_id: str, cleanup_storage: bool = False) -> None:
    """发出关闭信号，并短暂等待该有头浏览器退出。"""
    handle = _ACTIVE_HEADED_SESSIONS.get(session_id)
    if handle is not None:
        handle.close_event.set()
        try:
            await asyncio.wait_for(asyncio.shield(handle.task), timeout=5.0)
        except (TimeoutError, asyncio.CancelledError, Exception) as exc:
            log.debug("Headed browser close wait exception (tolerated): %s", exc)
            handle.task.cancel()
        finally:
            _ACTIVE_HEADED_SESSIONS.pop(session_id, None)

    if cleanup_storage:
        mark_hud_finished(session_id, False)
        import tempfile

        storage_path = Path(tempfile.gettempdir()) / f"divine_storage_{session_id}.json"
        with contextlib.suppress(Exception):
            storage_path.unlink(missing_ok=True)


def has_active_headed_browser(session_id: str) -> bool:
    """检查该会话当前是否有正在运行的有头浏览器。"""
    handle = _ACTIVE_HEADED_SESSIONS.get(session_id)
    return handle is not None and not handle.close_event.is_set() and not handle.task.done()
