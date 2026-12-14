"""M1d-29 的 api 包的端到端测试集。

这里的单个测试模块 (:mod:`test_auto_defect_e2e`) 驱动完整的 runner → categorizer → DefectAutoFiler → 外部问题 + Slack 任务链，针对一个测试容器 Postgres + Alembic 头部。标记为 ``@pytest.mark.e2e``，因此不会出现在默认的 ``pytest -m "not e2e"`` 选择器中；CI 需要通过 ``m1d-e2e`` 任务显式选择（参见 ``.github/workflows/ci.yml``）。

这不是一个导出库 —— 没有重新导出。测试直接从 :mod:`test_auto_defect_e2e` 导入。
"""
