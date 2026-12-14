"""DIVINE_WEB_DIST 设置时的静态单页应用服务测试（任务 5）。"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from divine_api.main import create_app


def test_serves_index_when_web_dist_set(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    dist = tmp_path / "web"
    dist.mkdir()
    (dist / "index.html").write_text("<!doctype html><title>divine</title>", encoding="utf-8")
    monkeypatch.setenv("DIVINE_WEB_DIST", str(dist))

    app = create_app()
    client = TestClient(app)
    resp = client.get("/")
    assert resp.status_code == 200
    assert "divine" in resp.text


def test_spa_deep_link_falls_back_to_index(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    dist = tmp_path / "web"
    dist.mkdir()
    (dist / "index.html").write_text("<!doctype html><title>divine</title>", encoding="utf-8")
    monkeypatch.setenv("DIVINE_WEB_DIST", str(dist))

    app = create_app()
    client = TestClient(app)
    resp = client.get("/cases/123")  # 客户端路由，没有这样的文件
    assert resp.status_code == 200
    assert "divine" in resp.text


def test_packaged_docs_screen_and_swagger_do_not_share_a_route(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    index = "<!doctype html><div id='root'>Divine</div>"
    (tmp_path / "index.html").write_text(index, encoding="utf-8")
    monkeypatch.setenv("DIVINE_WEB_DIST", str(tmp_path))
    client = TestClient(create_app())

    assert client.get("/docs").text == index
    swagger = client.get("/api/docs")
    assert swagger.status_code == 200
    assert "SwaggerUIBundle" in swagger.text
    assert "/api/docs/oauth2-redirect" in swagger.text
    assert "swaggerUIRedirectOauth2" in client.get("/api/docs/oauth2-redirect").text
    assert "/openapi.json" in swagger.text
    assert "/api/v1/documents" in client.get("/openapi.json").json()["paths"]


@pytest.mark.parametrize("missing_dist", [False, True])
def test_api_only_keeps_swagger_at_docs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, missing_dist: bool
) -> None:
    if missing_dist:
        monkeypatch.setenv("DIVINE_WEB_DIST", str(tmp_path))
    else:
        monkeypatch.delenv("DIVINE_WEB_DIST", raising=False)
    client = TestClient(create_app())

    swagger = client.get("/docs")
    assert "SwaggerUIBundle" in swagger.text
    assert "/docs/oauth2-redirect" in swagger.text
    assert "swaggerUIRedirectOauth2" in client.get("/docs/oauth2-redirect").text
    assert client.get("/api/docs").status_code == 404


def test_api_routes_still_work_under_static_mount(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dist = tmp_path / "web"
    dist.mkdir()
    (dist / "index.html").write_text("<!doctype html>", encoding="utf-8")
    monkeypatch.setenv("DIVINE_WEB_DIST", str(dist))

    app = create_app()
    client = TestClient(app)
    # /health 是内联存活探测 — 在 SPA 挂载之前注册
    resp = client.get("/health")
    assert resp.status_code in (200, 401)  # 路由存在（ok/auth）—— 不是SPA的html
    assert "<!doctype html>" not in resp.text


def test_unknown_api_path_404s_instead_of_reaching_the_mount(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """向运行 API 没有路由的路径发送 POST 请求不应返回 405 方法未允许。

    StaticFiles 在检查路径之前会拒绝所有非 GET 请求，因此在使用不同版本的 API 和 web 捆绑包时，缺少的路由会被报告为“方法未允许”——这看起来像是一个存在的路由的 bug。
    """
    dist = tmp_path / "web"
    dist.mkdir()
    (dist / "index.html").write_text("<!doctype html>", encoding="utf-8")
    monkeypatch.setenv("DIVINE_WEB_DIST", str(dist))

    app = create_app()
    client = TestClient(app)
    resp = client.post("/api/v1/no-such-route", json={})
    assert resp.status_code == 404, resp.text
    assert "older than the web bundle" in resp.json()["detail"]

    # GET 也不能默默地为 API 路径提供单页应用（SPA）的 JSON 调用 —— 一个 JSON 调用
    # 解析 index.html 并不容易诊断，就像 405 错误一样。
    get = client.get("/api/v1/no-such-route")
    assert get.status_code == 404
    assert "<!doctype html>" not in get.text
