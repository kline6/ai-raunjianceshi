"""create_app 工厂测试。"""

import pytest
from asgi_lifespan import LifespanManager
from divine_api.main import create_app
from divine_api.settings import Settings


@pytest.mark.asyncio
async def test_create_app_honors_injected_settings() -> None:
    """传递给 create_app 的自定义设置必须在生命周期启动后存活。"""
    custom = Settings(api_port=9999, log_level="DEBUG")
    app = create_app(settings=custom)
    async with LifespanManager(app):
        assert app.state.settings is custom
        assert app.state.settings.api_port == 9999
