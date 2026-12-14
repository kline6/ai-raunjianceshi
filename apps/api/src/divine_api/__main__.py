"""`python -m divine_api` 入口——直接运行 uvicorn。"""

import uvicorn

from divine_api.settings import get_settings


def main() -> None:
    """用 FastAPI 应用启动 uvicorn。

    使用 uvicorn 的工厂模式（``factory=True``），使 ``create_app`` 在
    fork 之后的 worker 内被调用——保持模块 import 无副作用
    （import 期不做 OTel / Prometheus 注册）。理由见
    :mod:`divine_api.main` 的 docstring。
    """
    settings = get_settings()
    uvicorn.run(
        "divine_api.main:create_app",
        factory=True,
        host=settings.api_host,
        port=settings.api_port,
        log_level=settings.log_level.lower(),
        reload=False,
    )


if __name__ == "__main__":
    main()
