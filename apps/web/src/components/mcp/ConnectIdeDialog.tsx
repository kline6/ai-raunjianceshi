import { Link } from "@tanstack/react-router";
import { AlertTriangle, Cpu, KeyRound, Zap } from "lucide-react";
import { useState } from "react";

import { CopyButton } from "@/components/shared/CopyButton";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  IDE_CLIENTS,
  KEY_PLACEHOLDER,
  NPM_PKG,
  SERVER_CMD,
  START_PROMPT,
  apiUrl,
  claudeCmd,
  installCmd,
  mcpJson,
  type IdeTab,
} from "@/components/mcp/connect-ide-commands";

/**
 * 把 Divine 接入你的 AI IDE —— 对外的 MCP 配置流程（Cursor /
 * Claude Code / 任何支持 MCP 的 agent）。密钥创建位于设置 → API
 * 密钥（一个密钥是持久化的、工作区作用域的凭证）；本对话框是一个
 * 通过占位符引用该密钥的复制粘贴接入指南。
 */

/** 已连接的 agent 可调用的生命周期工具。 */
const TOOLS = [
  "analyze_project",
  "generate_test_cases",
  "generate_backend_tests",
  "generate_frontend_tests",
  "run_backend_tests",
  "run_frontend_tests",
  "run_tests",
  "generate_report",
  "runs",
] as const;

function CodeBlock({ code }: { code: string }): React.ReactElement {
  return (
    <div className="relative">
      <pre className="overflow-x-auto rounded-md border border-border bg-bg-code p-3 pr-11 font-mono text-[11.5px] leading-relaxed text-fg-2">
        <code>{code}</code>
      </pre>
      <div className="absolute top-2 right-2">
        <CopyButton value={code} label="复制到剪贴板" />
      </div>
    </div>
  );
}

/** 推荐的单命令路径：安装器会写入 IDE 配置。 */
function FastestBlock({
  command,
  picker,
}: {
  command: string;
  picker?: boolean;
}): React.ReactElement {
  return (
    <div className="mb-3">
      <p className="mb-1.5 flex items-center gap-1.5 text-[11px] font-medium tracking-wide text-accent uppercase">
        <Zap className="h-3 w-3" aria-hidden="true" />
        最快方式 —— 一条命令
      </p>
      <CodeBlock code={command} />
      <p className="mt-1.5 text-[11px] text-fg-4">
        {picker
          ? "交互式选择器 —— 选一个客户端，它会替你写入配置。"
          : "会替你写入 IDE 的 MCP 配置。"}{" "}
        先运行{" "}
        <code className="rounded bg-bg-elev-2 px-1 font-mono text-[10.5px]">
          npx -y {NPM_PKG} login
        </code>{" "}
        保存你的密钥。
      </p>
    </div>
  );
}

/** 为偏好手动编辑配置的用户提供的次级手动路径。 */
function ManualBlock({ code, label }: { code: string; label?: string }): React.ReactElement {
  return (
    <details className="group">
      <summary className="cursor-pointer list-none text-[11px] font-medium text-fg-4 hover:text-fg-2">
        {label ?? "更想自己手动配置？"}
      </summary>
      <div className="mt-2">
        <CodeBlock code={code} />
      </div>
    </details>
  );
}

function StepShell({
  n,
  title,
  aside,
  children,
}: {
  n: number;
  title: string;
  aside?: React.ReactNode;
  children: React.ReactNode;
}): React.ReactElement {
  return (
    <section className="rounded-lg border border-border bg-bg-elev-1 p-4">
      <header className="mb-3 flex items-center justify-between gap-2">
        <div className="flex items-center gap-2.5">
          <span className="inline-flex h-5 w-5 items-center justify-center rounded-full bg-bg-elev-3 font-mono text-[11px] font-semibold text-fg-2">
            {n}
          </span>
          <h3 className="text-[13px] font-semibold text-fg-1">{title}</h3>
        </div>
        {aside}
      </header>
      {children}
    </section>
  );
}

export function ConnectIdeDialog(): React.ReactElement {
  const [open, setOpen] = useState(false);

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        setOpen(next);
      }}
    >
      <DialogTrigger asChild>
        <Button type="button" size="sm" variant="default" data-testid="connect-ide-trigger">
          <Cpu className="h-3.5 w-3.5" aria-hidden="true" />
          连接 IDE
        </Button>
      </DialogTrigger>
      <DialogContent className="max-h-[88vh] gap-0 overflow-y-auto p-0 sm:max-w-[560px]">
        <DialogHeader className="border-b border-border-subtle px-6 pt-6 pb-4">
          <DialogTitle className="text-[16px]">将 Divine 接入你的 AI IDE</DialogTitle>
          <DialogDescription className="text-[12.5px]">
            让 Cursor、Claude Code 或任意支持 MCP 的 agent 指向 Divine，然后让它生成并执行测试。
          </DialogDescription>
        </DialogHeader>

        <div className="flex flex-col gap-3 px-6 py-5">
          <div className="rounded-lg border border-border bg-bg-elev-1 p-4">
            <div className="mb-1.5 flex items-center justify-between">
              <h3 className="text-[13px] font-semibold text-fg-1">Divine API 端点</h3>
              <span className="font-mono text-[10.5px] text-fg-5">DIVINE_API_URL</span>
            </div>
            <p className="mb-2 text-[12px] text-fg-3">
              即当前这套自托管实例。你的 IDE / SDK 指向这里（每次安装的地址不同）。
            </p>
            <div className="relative">
              <div className="overflow-x-auto rounded-md border border-border bg-bg-code px-3 py-2 pr-11 font-mono text-[12px] text-fg-1">
                {apiUrl()}
              </div>
              <div className="absolute top-1.5 right-2">
                <CopyButton value={apiUrl()} label="复制端点 URL" />
              </div>
            </div>
          </div>

          <StepShell
            n={1}
            title="获取 API 密钥"
            aside={
              <Link
                to="/settings"
                onClick={() => {
                  setOpen(false);
                }}
                className="text-[12px] font-medium text-accent hover:underline"
                data-testid="connect-ide-open-settings"
              >
                设置 → API 密钥
              </Link>
            }
          >
            <p className="flex items-start gap-2 text-[12px] text-fg-3">
              <KeyRound className="mt-[1px] h-3.5 w-3.5 shrink-0 text-fg-4" aria-hidden="true" />
              在{" "}
              <span className="text-fg-2">设置 → API 密钥</span>中创建与管理工作区密钥。复制一个密钥，填入下方配置中{" "}
              <code className="rounded bg-bg-elev-2 px-1 font-mono text-[11px]">
                {KEY_PLACEHOLDER}
              </code>
              的位置。
            </p>
          </StepShell>

          <StepShell n={2} title="运行 Divine MCP 服务器">
            <p className="mb-2 text-[12px] text-fg-3">
              一个暴露生命周期工具的本地 stdio 服务器 —— 直接从{" "}
              <code className="rounded bg-bg-elev-2 px-1 font-mono text-[11px]">{NPM_PKG}</code>{" "}
              npm 包运行，无需安装任何东西。多数 IDE 会替你运行它（第 3 步）；这里是原始命令。
            </p>
            <CodeBlock code={SERVER_CMD} />
            <div className="mt-2 flex items-start gap-1.5 rounded-md border border-amber/25 bg-amber/[0.06] px-2.5 py-2 text-[11.5px] text-amber">
              <AlertTriangle className="mt-[1px] h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span className="text-fg-2">
                需要 <code className="font-mono text-[11px] text-fg-1">Node ≥ 18</code>。Python 会通过{" "}
                <code className="font-mono text-[11px] text-fg-1">uv</code> 自动准备 —— 也可以用{" "}
                <code className="font-mono text-[11px] text-fg-1">DIVINE_PYTHON</code> 指向一个
                已有的解释器。
              </span>
            </div>
          </StepShell>

          <StepShell
            n={3}
            title="添加到你的 IDE"
            aside={
              <a
                href="/docs/MCP-USAGE"
                className="text-[12px] font-medium text-accent hover:underline"
              >
                文档
              </a>
            }
          >
            <Tabs defaultValue="claude">
              <TabsList className="mb-3">
                <TabsTrigger value="claude" data-testid="connect-ide-tab-claude">
                  Claude Code
                </TabsTrigger>
                <TabsTrigger value="cursor">Cursor</TabsTrigger>
                <TabsTrigger value="windsurf">Windsurf</TabsTrigger>
                <TabsTrigger value="other">其他 IDE</TabsTrigger>
              </TabsList>

              {(["claude", "cursor", "windsurf"] as IdeTab[]).map((tab) => (
                <TabsContent key={tab} value={tab}>
                  <FastestBlock command={installCmd(IDE_CLIENTS[tab])} />
                  <ManualBlock code={tab === "claude" ? claudeCmd() : mcpJson()} />
                </TabsContent>
              ))}

              <TabsContent value="other">
                <FastestBlock command={`npx -y ${NPM_PKG} install`} picker />
                <ManualBlock code={mcpJson()} label="或把这段服务器配置粘贴到任意 MCP 客户端：" />
              </TabsContent>
            </Tabs>
            <p className="mt-2 text-[11px] text-fg-4">
              手动配置使用{" "}
              <code className="rounded bg-bg-elev-2 px-1 font-mono text-[10.5px]">
                {KEY_PLACEHOLDER}
              </code>{" "}
              —— 把它换成设置 → API 密钥 中的密钥。一键安装会提示输入密钥（或复用{" "}
              <code className="rounded bg-bg-elev-2 px-1 font-mono text-[10.5px]">
                npx -y {NPM_PKG} login
              </code>
              ).
            </p>
          </StepShell>

          <StepShell n={4} title="开始测试">
            <p className="mb-2 text-[12px] text-fg-3">
              在你的 AI 编辑器里输入这句话，剩下的它会自动完成：
            </p>
            <CodeBlock code={START_PROMPT} />
            <div className="mt-3">
              <p className="mb-1.5 text-[11px] font-medium tracking-wide text-fg-4 uppercase">
                agent 可调用的工具
              </p>
              <div className="flex flex-wrap gap-1.5">
                {TOOLS.map((t) => (
                  <span
                    key={t}
                    className="rounded-md border border-border-subtle bg-bg-elev-2 px-1.5 py-0.5 font-mono text-[10.5px] text-fg-3"
                  >
                    {t}
                  </span>
                ))}
              </div>
            </div>
          </StepShell>
        </div>

        <div className="border-t border-border-subtle px-6 py-4">
          <Button
            type="button"
            variant="default"
            className="w-full"
            onClick={() => {
              setOpen(false);
            }}
          >
            知道了
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
