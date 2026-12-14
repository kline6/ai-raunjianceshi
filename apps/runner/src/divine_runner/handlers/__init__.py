"""执行器侧的事件 handler 钩子。

每个模块暴露一个 async 函数，编排层
（``divine_runner.jobs.run_test_case``）在步骤转入值得关注的结果
（FAIL、ERROR、重试后 PASS）时调用它。handler 绝对不能把异常抛回
编排层 —— 每个 handler 都用 try/except 包住真正的逻辑，
这样即使下游流水线故障（缺陷归集器数据库不可用、slack 适配器挂掉）
也不会污染执行记录。
"""
