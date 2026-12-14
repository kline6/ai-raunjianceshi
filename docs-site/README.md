# Divine 文档站（M4-14）

Astro + Starlight 文档站。

```bash
cd docs-site
npm install
npm run dev      # local preview
npm run build    # static build → dist/
```

内容放在 `src/content/docs/`。API 参考页内嵌的是 API 在 `/openapi.json` 上实时提供的 OpenAPI schema。

## 发布说明是自动生成的

`src/content/docs/docs/changelog.md` **不要**手工编辑：
`scripts/sync-changelog.mjs` 会用 `packages/*/CHANGELOG.md`（由 release-please 写入）
加上各 `package.json` 里的当前版本号来生成这个页面。它挂在 `predev` 与 `prebuild` 上，
所以 `npm run dev` 或一次部署总是能取到最新的发布内容 —— 发版本身完全不需要改文档。

落地页 Hero 读取的是同一批 `package.json` 版本号，因此它不会宣传一个从未发布过的版本。

```bash
npm run sync:changelog   # regenerate on demand
```
