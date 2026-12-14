<!-- 一个 PR = 一条 ROADMAP 验收标准。 -->

## 改了什么

<!-- 变更的简短说明。 -->

## ROADMAP 验收标准

Closes #M<milestone>-<n>

## 检查清单

- [ ] 手动 TCM 在没有 LLM 时可用；MCP 与执行要求 LLM 就绪状态已校验
- [ ] 任何依赖 LLM 的功能都补上了能力/自主度门禁
- [ ] `make check-all` 通过（ruff + mypy + eslint + tsc）
- [ ] `make test` 通过（为新行为新增了测试）
- [ ] `make test-web` 通过（若改动了前端）
- [ ] 任何 schema 变更都加了 Alembic 迁移
- [ ] 密钥经 AES-GCM 处理；变更操作写入审计日志
- [ ] 文档已更新（`docs/*`、`ROADMAP.md` 复选框）

## 备注 / 待解问题

<!-- 评审者需要知道的事，或你尚未解决的问题。 -->
