import { defineConfig } from "astro/config";
import starlight from "@astrojs/starlight";

// Divine site: custom landing at `/`, Starlight docs under `/docs/*`.
export default defineConfig({
  site: "https://divine.kline.dev",
  integrations: [
    starlight({
      title: "Divine",
      description:
        "Divine 中文文档：MCP 原生、可自托管的测试平台，涵盖安装、AI 代理工作流、CI 集成，以及完整的 CLI、配置与 API 参考。",
      logo: {
        light: "./src/assets/logo-light.svg",
        dark: "./src/assets/logo-dark.svg",
        replacesTitle: true,
      },
      favicon: "/favicon.svg",
      social: [
        { icon: "github", label: "GitHub", href: "https://github.com/kline6/ai-raunjianceshi" },
      ],
      editLink: {
        baseUrl: "https://github.com/kline6/ai-raunjianceshi/edit/main/docs-site/",
      },
      components: {
        // 在原生页脚下追加 "powered by Kline" 品牌背书。
        Footer: "./src/components/DocsFooter.astro",
      },
      lastUpdated: true,
      head: [
        {
          tag: "script",
          attrs: { async: true, src: "https://www.googletagmanager.com/gtag/js?id=G-RH105WWMNF" },
        },
        {
          tag: "script",
          content:
            "window.dataLayer=window.dataLayer||[];function gtag(){dataLayer.push(arguments);}gtag('js',new Date());gtag('config','G-RH105WWMNF');",
        },
        {
          tag: "meta",
          attrs: { property: "og:image", content: "https://divine.kline.dev/og.png" },
        },
        {
          tag: "meta",
          attrs: { name: "twitter:card", content: "summary_large_image" },
        },
      ],
      sidebar: [
        {
          label: "从这里开始",
          items: [
            { label: "简介", link: "/docs/" },
            { label: "快速开始", link: "/docs/guides/getting-started/" },
            { label: "教程：第一次执行", link: "/docs/guides/tutorial/" },
          ],
        },
        {
          label: "安装",
          items: [
            { label: "本地一键包（一条命令）", link: "/docs/install/local-bundle/" },
            { label: "MCP 服务端（IDE Agent）", link: "/docs/install/mcp-server/" },
            { label: "Docker Compose", link: "/docs/install/docker/" },
            { label: "Kubernetes（Helm）", link: "/docs/install/kubernetes/" },
            { label: "从源码安装", link: "/docs/install/from-source/" },
          ],
        },
        {
          label: "核心概念",
          items: [
            { label: "Divine 是怎么工作的", link: "/docs/concepts/how-it-works/" },
            {
              label: "黑盒、灰盒、白盒",
              link: "/docs/concepts/testing-approaches/",
            },
            { label: "项目、测试用例与执行", link: "/docs/concepts/data-model/" },
            { label: "证据与产物", link: "/docs/concepts/evidence/" },
            { label: "LLM 就绪状态", link: "/docs/reference/llm-readiness/" },
          ],
        },
        {
          label: "指南",
          items: [
            { label: "在 IDE Agent 中测试", link: "/docs/guides/agent-workflow/" },
            { label: "从 URL 做黑盒测试", link: "/docs/guides/blackbox-testing/" },
            { label: "白盒：运行你自己的测试集", link: "/docs/guides/whitebox-testing/" },
            { label: "失败信息包", link: "/docs/guides/failure-context/" },
            { label: "自带 LLM", link: "/docs/guides/llm-setup/" },
            { label: "用 GitHub Action 做 CI", link: "/docs/guides/ci-github-action/" },
            { label: "生产环境自托管", link: "/docs/guides/self-hosting/" },
          ],
        },
        {
          label: "参考",
          items: [
            { label: "MCP 工具", link: "/docs/reference/mcp-tools/" },
            { label: "CLI", link: "/docs/reference/cli/" },
            { label: "divine.config.json", link: "/docs/reference/configuration/" },
            { label: "REST API", link: "/docs/reference/api/" },
            { label: "环境变量", link: "/docs/reference/environment/" },
          ],
        },
        {
          label: "帮助",
          items: [
            { label: "故障排查", link: "/docs/help/troubleshooting/" },
            { label: "常见问题", link: "/docs/help/faq/" },
          ],
        },
        {
          label: "版本发布",
          items: [
            // 该页面由 scripts/sync-changelog.mjs（predev/prebuild）从根目录的
            // CHANGELOG.md 生成 —— 不要手工编辑。
            { label: "发布说明", link: "/docs/changelog/" },
          ],
        },
      ],
    }),
  ],
});
