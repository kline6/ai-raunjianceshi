import {
  Loader2,
  PanelRightClose,
  Send,
  ShieldAlert,
  Sparkles,
  Zap,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { Gated } from "@/components/gating/Gated";
import { Button } from "@/components/ui/button";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip";
import { fetchLlmModels } from "@/lib/api-client";
import {
  fetchChatHistory,
  streamChat,
  stripToolEnvelopes,
  type ChatMessageInput,
  type ChatToolEvent,
} from "@/lib/chat-client";
import { providerLabel } from "@/lib/llm-vendors";
import { usePermissions } from "@/hooks/use-permissions";
import { isEditable } from "@/lib/utils";
import { useActiveWorkspace } from "@/stores/use-active-workspace";
import { useAiPanel } from "@/stores/use-ai-panel";
import { useCapabilities } from "@/stores/use-capabilities";

/**
 * 右侧 agent 面板（可缩放，默认 380px）。包在 `<Gated feature="ai_conversation">` 中
 * 因此它在 ZERO 层级渲染 `null`，布局网格随之折叠（由
 * 上游（在 `_app.tsx` 中）。在 LOCAL/CLOUD 下它流式返回对话模式回复
 * 通过 SSE 传输（`POST /agent/chat`，M3-12 / M3-13）。
 *
 * 会话存在服务端，以 `agent_session_id` 为键，并在
 * 挂载，因此刷新后对话仍在。待处理的变更工具卡片提供
 * 批准 / 拒绝：批准会用用户的重新发送工具信封
 * 确认；拒绝则指示 agent 丢弃它。「自动批准」开关
 * 发送按钮旁的开关无需逐卡点击即可应用提议的修改 —— 该开关
 * 本身就是明确的人类决策（AUTONOMY.md），并以警告形式呈现。
 */

const SESSION_KEY = "divine.agentSessionId";
const AUTO_APPROVE_KEY = "divine.agentAutoApprove";
const TOGGLE_HINT =
  typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.platform) ? "⌘J" : "Ctrl+J";
/** 面板本地的模型选择。刻意不用工作区配置：切换
 * 聊天时切换模型是对话行为，而不是租户配置变更。 */
const MODEL_KEY = "divine.agentModel";
const WIDTH_KEY = "divine.aiPanelWidth";
const MIN_WIDTH = 300;
const MAX_WIDTH = 800;
const DEFAULT_WIDTH = 380;
/** 会变更用例的工具 —— 只有这些需要（或可被自动）批准。 */
const MUTATION_TOOLS = new Set(["case.set_steps", "case.update_meta"]);
/** 阻止自动批准链在多个模型轮次间失控蔓延。 */
const AUTO_CHAIN_LIMIT = 6;

function readWidth(): number {
  try {
    const raw = localStorage.getItem(WIDTH_KEY);
    if (!raw) return DEFAULT_WIDTH;
    const parsed = parseInt(raw, 10);
    if (isNaN(parsed) || parsed < MIN_WIDTH || parsed > MAX_WIDTH) return DEFAULT_WIDTH;
    return parsed;
  } catch {
    return DEFAULT_WIDTH;
  }
}

function readAutoApprove(): boolean {
  try {
    return localStorage.getItem(AUTO_APPROVE_KEY) === "1";
  } catch {
    return false;
  }
}

function readModel(): string | null {
  try {
    return localStorage.getItem(MODEL_KEY);
  } catch {
    return null;
  }
}

interface ChatTurn {
  role: "user" | "assistant";
  content: string;
  /** 挂起的工具调用请求以确认卡片形式呈现（自主度硬性轨道）。 */
  tool?: ChatToolEvent;
}

export function AiPanel({ floating = false }: { floating?: boolean } = {}): React.ReactElement {
  return (
    <Gated feature="ai_conversation" fallback={null}>
      <AiPanelInner floating={floating} />
    </Gated>
  );
}

function ThinkingDots(): React.ReactElement {
  return (
    <span className="inline-flex items-center gap-1 py-1" aria-label="代理正在工作">
      {[0, 1, 2].map((i) => (
        <span
          key={i}
          className="h-1.5 w-1.5 animate-pulse rounded-full bg-fg-4"
          style={{ animationDelay: `${i * 150}ms` }}
        />
      ))}
    </span>
  );
}

function AiPanelInner({ floating }: { floating: boolean }): React.ReactElement | null {
  const capabilities = useCapabilities((s) => s.capabilities);
  const provider = capabilities?.llm?.provider
    ? providerLabel(capabilities.llm.provider)
    : "未知";
  const configuredModel = capabilities?.llm?.model ?? null;
  const providerKey = capabilities?.llm?.provider ?? null;
  const workspaceId = useActiveWorkspace((s) => s.workspaceId);
  const autonomy = capabilities?.autonomy?.default ?? "manual";
  const { canWriteTests } = usePermissions();

  const isOpen = useAiPanel((s) => s.isOpen);
  const toggle = useAiPanel((s) => s.toggle);

  // ⌘J / Ctrl+J 可在外壳任意位置切换该面板。
  useEffect(() => {
    const onKey = (e: KeyboardEvent): void => {
      if (e.defaultPrevented || isEditable(e.target)) return;
      if (e.key.toLowerCase() === "j" && (e.metaKey || e.ctrlKey) && !e.shiftKey && !e.altKey) {
        e.preventDefault();
        toggle();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [toggle]);

  const [models, setModels] = useState<string[]>([]);
  const [model, setModel] = useState<string | null>(readModel);
  // 每次渲染以及下面的 effects 中都会询问成员关系，而列表
  // 就是服务商提供的那些 —— 所以每次变化只建一次索引，而不是
  // 每次都重新扫描。
  const offered = useMemo(() => new Set(models), [models]);
  // 已配置的模型可能早于目录；它仍应出现在列表中。
  const options = useMemo(
    () =>
      configuredModel !== null && !offered.has(configuredModel)
        ? [configuredModel, ...models]
        : models,
    [configuredModel, offered, models],
  );

  const [width, setWidth] = useState<number>(readWidth);
  const widthRef = useRef(width);
  widthRef.current = width;
  const isResizingRef = useRef(false);

  // 若在拖拽中途被卸载，清理 resize 监听器
  const cleanupResizeRef = useRef<(() => void) | null>(null);
  useEffect(() => {
    return () => {
      if (cleanupResizeRef.current) {
        cleanupResizeRef.current();
      }
    };
  }, []);

  const startResize = useCallback((e: React.MouseEvent) => {
    e.preventDefault();
    isResizingRef.current = true;
    document.body.style.cursor = "col-resize";
    document.body.style.userSelect = "none";

    let lastWidth = widthRef.current;

    const onMouseMove = (moveEvent: MouseEvent) => {
      if (!isResizingRef.current) return;
      const nextWidth = Math.min(
        Math.max(window.innerWidth - moveEvent.clientX, MIN_WIDTH),
        Math.min(MAX_WIDTH, typeof window !== "undefined" ? window.innerWidth * 0.7 : MAX_WIDTH),
      );
      lastWidth = nextWidth;
      setWidth(nextWidth);
      // 注意：我们把 localStorage.setItem 推迟到 mouseup，以避免掉帧
    };

    const onMouseUp = () => {
      isResizingRef.current = false;
      document.body.style.cursor = "";
      document.body.style.userSelect = "";
      window.removeEventListener("mousemove", onMouseMove);
      window.removeEventListener("mouseup", onMouseUp);
      cleanupResizeRef.current = null;
      try {
        localStorage.setItem(WIDTH_KEY, String(lastWidth));
      } catch {
        // 忽略隐私模式 / 存储配额错误
      }
    };

    cleanupResizeRef.current = () => {
      isResizingRef.current = false;
      document.body.style.cursor = "";
      document.body.style.userSelect = "";
      window.removeEventListener("mousemove", onMouseMove);
      window.removeEventListener("mouseup", onMouseUp);
    };

    window.addEventListener("mousemove", onMouseMove);
    window.addEventListener("mouseup", onMouseUp);
  }, []);

  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [input, setInput] = useState("");
  const [streaming, setStreaming] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [autoApprove, setAutoApprove] = useState(readAutoApprove);
  const abortRef = useRef<AbortController | null>(null);
  const sessionRef = useRef<string | null>(localStorage.getItem(SESSION_KEY));
  const threadEndRef = useRef<HTMLDivElement>(null);
  // 给异步流回调用的镜像变量，否则它们会捕获到过期状态。
  const autoApproveRef = useRef(autoApprove);
  // 为异步流回调镜像**生效中**的选择，否则它们会
  // 陈旧状态。除非服务商确实提供，否则为 null：记住的选择
  // 来自另一家服务商工作区的请求本会被发出并被拒。
  const modelRef = useRef<string | null>(null);
  const pendingToolRef = useRef<ChatToolEvent | null>(null);
  const autoChainRef = useRef(0);

  useEffect(() => {
    autoApproveRef.current = autoApprove;
  }, [autoApprove]);

  useEffect(() => {
    modelRef.current = model !== null && offered.has(model) ? model : null;
  }, [model, offered]);

  // 该服务商向选择器提供的模型。没有任何模型的
  // 目录（或读取失败）会让列表为空，头部回退为
  // 为指出已配置的模型，就像还没有选择器时那样。
  useEffect(() => {
    if (!workspaceId || !providerKey) return;
    let live = true;
    void fetchLlmModels(workspaceId, providerKey)
      .then((found) => {
        if (live) setModels(found.map((m) => m.id));
      })
      .catch(() => {
        if (live) setModels([]);
      });
    return () => {
      live = false;
    };
  }, [workspaceId, providerKey]);

  // 丢弃一个本服务商不提供的记忆选项 —— 工作区可能
  // 自存储以来已被重新指向另一家服务商。
  useEffect(() => {
    if (models.length === 0 || model === null || offered.has(model)) return;
    setModel(null);
    try {
      localStorage.removeItem(MODEL_KEY);
    } catch {
      /* 私有模式 —— 仅驻留内存 */
    }
  }, [models, model, offered]);

  // 让最新一轮对话 / 流式 token 保持在视野内 —— 展开之后也是，因为
  // 折叠的侧栏会卸载该对话线程，重新挂载后滚动到顶部。
  useEffect(() => {
    threadEndRef.current?.scrollIntoView({ block: "end" });
  }, [turns, streaming, isOpen]);

  // 挂载时恢复上一次会话，使刷新后仍保留对话。
  useEffect(() => {
    const saved = sessionRef.current;
    if (!saved) {
      setLoading(false);
      return;
    }
    void fetchChatHistory(saved).then((history) => {
      setTurns(history.map((m) => ({ role: m.role as ChatTurn["role"], content: m.content })));
      setLoading(false);
    });
  }, []);

  const pickModel = (next: string): void => {
    setModel(next);
    try {
      localStorage.setItem(MODEL_KEY, next);
    } catch {
      /* 私有模式 —— 仅驻留内存 */
    }
  };

  const toggleAutoApprove = (): void => {
    setAutoApprove((prev) => {
      const next = !prev;
      try {
        localStorage.setItem(AUTO_APPROVE_KEY, next ? "1" : "0");
      } catch {
        /* 私有模式 —— 仅驻留内存 */
      }
      return next;
    });
  };

  const send = async (): Promise<void> => {
    const text = input.trim();
    if (!text || streaming) return;
    autoChainRef.current = 0; // 新的用户轮次 —— 重置自动批准额度
    setInput("");
    await runTurn(text);
  };

  /** 批准一个挂起的变更：只发送服务端下发的 call id。 */
  const approveTool = (tool: ChatToolEvent): void => {
    if (streaming || !tool.call_id) return;
    clearPendingTool(tool);
    void runTurn("已批准 —— 请应用。", { approvedTool: tool });
  };

  /** 拒绝一个挂起的变更：让 agent 丢弃该请求。 */
  const rejectTool = (tool: ChatToolEvent): void => {
    clearPendingTool(tool);
    void runTurn(`已拒绝 ${tool.tool} 请求 —— 请不要应用。`);
  };
  const clearPendingTool = (tool: ChatToolEvent): void => {
    setTurns((prev) =>
      prev.map((t) => {
        if (t.tool !== tool) return t;
        const rest: ChatTurn = { ...t };
        delete rest.tool;
        return rest;
      }),
    );
  };

  const runTurn = async (
    text: string,
    options?: { approvedTool?: ChatToolEvent },
  ): Promise<void> => {
    setError(null);
    pendingToolRef.current = null;
    const history: ChatMessageInput[] = [
      ...turns.map((t) => ({ role: t.role, content: t.content }) satisfies ChatMessageInput),
      { role: "user", content: text },
    ];
    // 乐观渲染用户这一轮 + 一个空的助手轮以占位。
    setTurns((prev) => [
      ...prev,
      { role: "user", content: text },
      { role: "assistant", content: "" },
    ]);
    setStreaming(true);

    const controller = new AbortController();
    abortRef.current = controller;

    const appendDelta = (delta: string): void => {
      setTurns((prev) => {
        const next = [...prev];
        const last = next[next.length - 1];
        if (last && last.role === "assistant") {
          next[next.length - 1] = { ...last, content: last.content + delta };
        }
        return next;
      });
    };

    try {
      await streamChat(
        history,
        {
          onProgress: (sessionId) => {
            sessionRef.current = sessionId;
            localStorage.setItem(SESSION_KEY, sessionId);
          },
          onToken: appendDelta,
          onTool: (tool) => {
            pendingToolRef.current = tool;
            setTurns((prev) => {
              const next = [...prev];
              const last = next[next.length - 1];
              if (last && last.role === "assistant") {
                next[next.length - 1] = { ...last, tool };
              }
              return next;
            });
          },
          onError: (message) => setError(message),
        },
        controller.signal,
        {
          approvedTool: options?.approvedTool ?? null,
          sessionId: sessionRef.current,
          model: modelRef.current,
        },
      );
    } catch {
      setError("对话流已中断。");
    } finally {
      setStreaming(false);
      abortRef.current = null;
      maybeAutoApprove();
    }
  };

  /** 流稳定之后：若已开启自动批准，则应用提议的修改。 */
  const maybeAutoApprove = (): void => {
    const pending = pendingToolRef.current;
    pendingToolRef.current = null;
    if (
      !autoApproveRef.current ||
      pending === null ||
      !pending.call_id ||
      !MUTATION_TOOLS.has(pending.tool) ||
      autoChainRef.current >= AUTO_CHAIN_LIMIT
    ) {
      return;
    }
    autoChainRef.current += 1;
    // 延后执行，以便 streaming=false 的状态刷新先落定，再进入下一次执行。
    setTimeout(() => {
      clearPendingTool(pending);
      void runTurn("已批准 —— 请应用。", { approvedTool: pending });
    }, 0);
  };

  if (!isOpen) {
    if (floating) return null;
    return (
      <aside
        className="hidden h-full w-12 shrink-0 flex-col items-center border-l border-border-subtle bg-bg-elev-1 pt-2 xl:flex"
        data-testid="ai-panel-collapsed"
      >
        <TooltipProvider delayDuration={150}>
          <Tooltip>
            <TooltipTrigger asChild>
              <button
                type="button"
                aria-label={`打开 Divine AI 代理（${TOGGLE_HINT}）`}
                title={`打开 Divine AI 代理（${TOGGLE_HINT}）`}
                aria-expanded={false}
                data-testid="ai-panel-expand"
                onClick={toggle}
                className="relative flex h-8 w-8 items-center justify-center rounded-full bg-accent/15 text-accent hover:bg-accent/25 focus:outline-none focus:ring-2 focus:ring-accent"
              >
                <Sparkles className="h-4 w-4" />
                {streaming ? (
                  <span className="absolute right-0 top-0 h-2 w-2 animate-pulse rounded-full bg-accent" />
                ) : null}
              </button>
            </TooltipTrigger>
            <TooltipContent side="left">
              <span>打开 AI 对话（{TOGGLE_HINT}）</span>
            </TooltipContent>
          </Tooltip>
        </TooltipProvider>
      </aside>
    );
  }

  return (
    <aside
      style={{ width: `${width}px` }}
      className={floating
        ? "fixed inset-y-0 right-0 z-40 flex w-[380px] max-w-full flex-col border-l border-border bg-bg-elev-1 shadow-xl sm:bottom-4 sm:right-4 sm:top-[75px] sm:max-w-[calc(100vw-32px)] sm:rounded-2xl sm:border"
        : "relative hidden h-full w-[380px] shrink-0 flex-col border-l border-border-subtle bg-bg-elev-1 xl:flex"}
      aria-label="Divine AI"
      onKeyDown={(event) => {
        if (floating && event.key === "Escape" && !event.defaultPrevented) toggle();
      }}
      data-testid="ai-panel"
    >
      {/* 沿左边框的可拖拽缩放手柄，并支持键盘无障碍操作 */}
      <div
        role="separator"
        aria-orientation="vertical"
        aria-label="调整 AI 面板宽度"
        aria-valuenow={width}
        aria-valuemin={MIN_WIDTH}
        aria-valuemax={MAX_WIDTH}
        tabIndex={0}
        onKeyDown={(e) => {
          if (e.key === "ArrowLeft") {
            e.preventDefault();
            const next = Math.min(MAX_WIDTH, width + 20);
            setWidth(next);
            try {
              localStorage.setItem(WIDTH_KEY, String(next));
            } catch {
              // 忽略存储错误
            }
          } else if (e.key === "ArrowRight") {
            e.preventDefault();
            const next = Math.max(MIN_WIDTH, width - 20);
            setWidth(next);
            try {
              localStorage.setItem(WIDTH_KEY, String(next));
            } catch {
              // 忽略存储错误
            }
          }
        }}
        onMouseDown={startResize}
        title="拖动或用方向键调整面板宽度"
        className="group absolute inset-y-0 -left-1 z-20 flex w-2 cursor-col-resize items-center justify-center hover:bg-accent/20 active:bg-accent/40 focus:bg-accent/20 focus:outline-none transition-colors"
      >
        <div className="h-8 w-0.5 rounded-full bg-border group-hover:bg-accent group-active:bg-accent group-focus:bg-accent transition-colors" />
      </div>

      <div className="flex h-[47px] items-center gap-2 border-b border-border-subtle px-4">
        <span
          className="flex h-7 w-7 items-center justify-center rounded-full bg-accent/15 text-accent"
          aria-hidden="true"
        >
          <Sparkles className="h-4 w-4" />
        </span>
        <div className="flex min-w-0 flex-col">
          <span className="truncate text-[12.5px] font-semibold text-fg-1">Divine AI 代理</span>
          {models.length > 0 ? (
            <span className="flex min-w-0 items-center gap-1 font-mono text-[10.5px] text-fg-4">
              <select
                value={model ?? configuredModel ?? ""}
                onChange={(e) => pickModel(e.target.value)}
                aria-label="模型"
                title={`${provider} · ${autonomy}`}
                data-testid="ai-panel-model"
                className="min-w-0 max-w-[150px] truncate rounded border border-transparent bg-transparent font-mono text-[10.5px] text-fg-4 outline-none hover:border-border focus:border-accent"
              >
                {options.map((id) => (
                  <option key={id} value={id}>
                    {id}
                  </option>
                ))}
              </select>
              <span className="shrink-0">· {autonomy}</span>
            </span>
          ) : (
            <span
              className="truncate font-mono text-[10.5px] text-fg-4"
              data-testid="ai-panel-subtitle"
            >
              {provider}:{configuredModel ?? "—"} · {autonomy}
            </span>
          )}
        </div>
        <div className="ml-auto flex items-center gap-1">
          {turns.length > 0 ? (
            <button
              type="button"
              aria-label="清空对话"
              data-testid="ai-panel-clear"
              onClick={() => {
                sessionRef.current = null;
                localStorage.removeItem(SESSION_KEY);
                setTurns([]);
              }}
              className="rounded-md px-2 py-1 text-[11px] text-fg-4 hover:bg-bg-elev-2 hover:text-fg-1"
            >
              新对话
            </button>
          ) : null}
          <button
            type="button"
            aria-label={`收起 Divine AI 代理（${TOGGLE_HINT}）`}
            title={`收起（${TOGGLE_HINT}）`}
            aria-expanded={true}
            data-testid="ai-panel-collapse"
            onClick={toggle}
            className="rounded-md p-1.5 text-fg-4 hover:bg-bg-elev-2 hover:text-fg-1"
          >
            <PanelRightClose className="h-4 w-4" />
          </button>
        </div>
      </div>

      <div className="flex-1 space-y-3 overflow-y-auto px-4 py-4" data-testid="ai-panel-thread">
        {loading ? (
          <div className="rounded-md border border-border bg-bg-elev-2 px-3 py-2.5 text-[12px] text-fg-4">
            正在恢复对话…
          </div>
        ) : null}
        {!loading && turns.length === 0 ? (
          <div className="rounded-md border border-border bg-bg-elev-2 px-3 py-2.5">
            <div className="mb-1 text-[10px] font-medium uppercase tracking-[0.07em] text-fg-5">
              代理
            </div>
            <p className="text-[12.5px] text-fg-3">
              可以问我用例、执行、缺陷或覆盖率相关的问题 —— 也可以让我修改某个测试用例，我会先把改动
              提出来等你确认。
            </p>
          </div>
        ) : null}

        {turns.map((turn, i) => {
          const body = turn.role === "assistant" ? stripToolEnvelopes(turn.content) : turn.content;
          const isLast = i === turns.length - 1;
          return (
            <div
              key={i}
              className={`rounded-md border px-3 py-2.5 ${
                turn.role === "user"
                  ? "border-border-subtle bg-bg-elev-2"
                  : "border-violet/30 bg-violet/5"
              }`}
            >
              <div className="mb-1 text-[10px] font-medium uppercase tracking-[0.07em] text-fg-5">
                {turn.role === "user" ? "你" : "代理"}
              </div>
              {body ? (
                <p className="whitespace-pre-wrap text-[12.5px] text-fg-2">{body}</p>
              ) : turn.role === "assistant" && streaming && isLast ? (
                <ThinkingDots />
              ) : null}
              {turn.tool ? (
                <div
                  className="mt-2 rounded border border-amber/30 bg-amber/10 px-2 py-1.5 text-[11.5px] text-amber"
                  data-testid="ai-tool-confirm"
                >
                  <p className="mb-1.5">
                    代理请求执行{" "}
                    <span className="font-mono font-semibold">{turn.tool.tool}</span>
                    {turn.tool.tool === "case.set_steps" || turn.tool.tool === "case.update_meta"
                      ? " —— 批准前请先核对上面的参数。"
                      : "。"}
                  </p>
                  <div className="flex items-center gap-2">
                    {canWriteTests ? (
                      <button
                        type="button"
                        data-testid="ai-tool-approve"
                        disabled={streaming}
                        onClick={() => {
                          const t = turn.tool;
                          if (t) void approveTool(t);
                        }}
                        className="rounded-md bg-accent px-2.5 py-1 text-[11.5px] font-medium text-accent-fg hover:opacity-90 disabled:opacity-50"
                      >
                        批准并执行
                      </button>
                    ) : null}
                    <button
                      type="button"
                      data-testid="ai-tool-reject"
                      disabled={streaming}
                      onClick={() => {
                        const t = turn.tool;
                        if (t) rejectTool(t);
                      }}
                      className="rounded-md border border-border bg-bg-elev-1 px-2.5 py-1 text-[11.5px] font-medium text-fg-2 hover:bg-bg-elev-2 disabled:opacity-50"
                    >
                      拒绝
                    </button>
                  </div>
                </div>
              ) : null}
            </div>
          );
        })}
        <div ref={threadEndRef} />
      </div>

      {streaming ? (
        <div
          className="flex items-center gap-2 border-t border-border-subtle px-3 py-1.5 text-[11px] text-fg-4"
          data-testid="ai-panel-working"
          aria-live="polite"
        >
          <Loader2 className="h-3 w-3 animate-spin" aria-hidden="true" />
          代理正在工作…
        </div>
      ) : null}

      {error ? (
        <div className="border-t border-border-subtle px-3 py-2 text-[11.5px] text-red">
          {error}
        </div>
      ) : null}

      <div className="border-t border-border-subtle p-3" data-testid="ai-panel-composer">
        <div className="flex items-end gap-2">
          <textarea
            rows={2}
            value={input}
            disabled={streaming}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                void send();
              }
            }}
            placeholder="向代理提问…"
            className="flex-1 resize-none rounded-md border border-border bg-bg-elev-2 px-2 py-1.5 text-[12.5px] text-fg-1 placeholder:text-fg-5 outline-none focus:border-accent disabled:cursor-not-allowed disabled:opacity-60"
            data-testid="ai-panel-composer-input"
          />
          {canWriteTests ? (
            <Button
              type="button"
              size="icon-sm"
              variant={autoApprove ? "default" : "outline"}
              aria-pressed={autoApprove}
              aria-label="自动批准代理改动"
              title={
                autoApprove
                  ? "自动批准已开启 —— 提议的改动将直接应用，不再询问"
                  : "自动批准代理改动"
              }
              onClick={toggleAutoApprove}
              className={autoApprove ? "" : "border-border bg-bg-elev-2 text-fg-1"}
              data-testid="ai-panel-autoapprove"
            >
              <Zap className="h-3.5 w-3.5" aria-hidden="true" />
            </Button>
          ) : null}
          <Button
            type="button"
            size="icon-sm"
            variant="outline"
            disabled={streaming || input.trim().length === 0}
            aria-label="发送"
            onClick={() => void send()}
            className="border-border bg-bg-elev-2 text-fg-1"
            data-testid="ai-panel-send"
          >
            <Send className="h-3.5 w-3.5" aria-hidden="true" />
          </Button>
        </div>
        {autoApprove ? (
          <p
            className="mt-1.5 flex items-center gap-1 text-[10.5px] text-amber"
            data-testid="ai-panel-autoapprove-warning"
          >
            <ShieldAlert className="h-3 w-3 shrink-0" aria-hidden="true" />
            正在未经确认地自动批准代理改动
          </p>
        ) : null}
      </div>
    </aside>
  );
}
