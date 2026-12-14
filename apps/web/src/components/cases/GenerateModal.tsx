import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  Check,
  CheckCircle2,
  CircleDot,
  Compass,
  FileJson,
  Keyboard,
  Link2,
  ListFilter,
  Loader2,
  MousePointerClick,
  Pencil,
  Play,
  Plus,
  RefreshCw,
  ScanText,
  Sparkles,
  Trash2,
  Upload,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { Gated } from "@/components/gating/Gated";
import { useFeatureEnabled } from "@/hooks/use-feature-enabled";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import type { McpProvidersPage } from "@/hooks/use-integrations";
import { api, ApiError } from "@/lib/api-client";
import type { components } from "@/lib/api-types";
import {
  cancelRecorderSession,
  finalizeRecorderSession,
  generateCrawler,
  generateOpenApi,
  generatePrd,
  getRecorderSession,
  resumeRecorderSession,
  startRecorderSession,
  syncRecorderSession,
  type GeneratorCaseEvent,
  type GeneratorCompleteEvent,
  type GeneratorErrorEvent,
  type RecorderCapturedEvent,
  type RecorderSessionStartResponse,
} from "@/lib/generator-client";
import { cn } from "@/lib/utils";

type Suite = components["schemas"]["SuitePublic"];

const EMAIL_PATTERN = /@/;
function toDynamicVariableTemplate(text: string): string {
  if (EMAIL_PATTERN.test(text)) {
    return "{{email}}";
  }
  const clean = text.toLowerCase().replace(/[^a-z0-9]/g, "_").slice(0, 16);
  return `{{${clean || "var"}}}`;
}


export type GeneratorStrategy = "openapi" | "crawler" | "recorder" | "prd";

interface StrategyMeta {
  id: GeneratorStrategy;
  label: string;
  icon: React.ComponentType<{ className?: string }>;
  target: string;
  mcp: string;
  description: string;
}

const STRATEGIES: StrategyMeta[] = [
  {
    id: "prd",
    label: "cases.prd",
    icon: Sparkles,
    target: "CUSTOM",
    mcp: "LLM",
    description: "gen.prdDescription",
  },
  {
    id: "openapi",
    label: "cases.openapi",
    icon: FileJson,
    target: "BE_REST",
    mcp: "api-mcp",
    description: "gen.openapiDescription",
  },
  {
    id: "crawler",
    label: "cases.crawl",
    icon: Link2,
    target: "FE_WEB",
    mcp: "playwright-mcp",
    description: "gen.crawlerDescription",
  },
  {
    id: "recorder",
    label: "cases.record",
    icon: CircleDot,
    target: "FE_WEB",
    mcp: "playwright-mcp",
    description: "gen.recorderDescription",
  },
];

type Step = "select" | "configure" | "run";
type RunStatus = "idle" | "running" | "done" | "error";

interface GenerateModalProps {
  open: boolean;
  onClose: () => void;
  suites: Suite[];
  projectId: string | null;
  /** 来自分裂按钮下拉的深链入口；直接跳到配置页。 */
  initialStrategy?: GeneratorStrategy;
}

/** McpProvider 药丸 —— 由所选策略自动解析（此处只读）。 */
function McpPill({ name }: { name: string }): React.ReactElement {
  return (
    <span
      data-testid="gen-mcp-pill"
      className="inline-flex items-center gap-1.5 rounded-md border border-border bg-bg-elev-1 px-2 py-0.5 font-mono text-[11px] text-fg-3"
    >
      <span className="h-1.5 w-1.5 rounded-full bg-accent" aria-hidden="true" />
      {name}
    </span>
  );
}

export function GenerateModal({
  open,
  onClose,
  suites,
  projectId,
  initialStrategy,
}: GenerateModalProps): React.ReactElement {
  const { t, i18n } = useTranslation();
  const queryClient = useQueryClient();
  const abortRef = useRef<AbortController | null>(null);

  const [step, setStep] = useState<Step>(initialStrategy ? "configure" : "select");
  const [strategy, setStrategy] = useState<GeneratorStrategy | null>(initialStrategy ?? null);

  // 共用配置
  const [selectedSuiteId, setSuiteId] = useState("");
  const suiteId = suites.find((suite) => suite.id === selectedSuiteId)?.id ?? suites[0]?.id ?? "";

  const aiEnabled = useFeatureEnabled("ai_generation");
  const [prdText, setPrdText] = useState("");
  const prdIssue = !prdText.trim() ? t("gen.blank") : prdText.trim().length > 200_000 ? t("gen.long") : null;

  // OpenAPI 配置
  const [specMode, setSpecMode] = useState<"url" | "paste">("url");
  const [specUrl, setSpecUrl] = useState("");
  const [specContent, setSpecContent] = useState("");

  // 爬虫配置
  const [startUrl, setStartUrl] = useState("");
  const [maxDepth, setMaxDepth] = useState(2);
  const [maxPages, setMaxPages] = useState(20);

  // 录制器配置
  const [caseName, setCaseName] = useState("");
  const [mcpProvider, setMcpProvider] = useState("playwright-mcp");

  // 执行状态
  const [status, setStatus] = useState<RunStatus>("idle");
  const [phase, setPhase] = useState<string | null>(null);
  const [cases, setCases] = useState<GeneratorCaseEvent[]>([]);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [completeCount, setCompleteCount] = useState<number | null>(null);
  const [reviewNote, setReviewNote] = useState<string | null>(null);
  const [recorderSession, setRecorderSession] = useState<RecorderSessionStartResponse | null>(null);

  const { data: providersData } = useQuery<McpProvidersPage>({
    queryKey: ["mcp", "providers"],
    queryFn: async () => (await api.get<McpProvidersPage>("/mcp/providers")).data,
    enabled: open && strategy === "recorder",
  });

  const browserProviders = useMemo(() => {
    if (!providersData?.items) return [];
    const browserRe = /playwright|browser/i;
    return providersData.items.filter(
      (p) => p.kind === "FE_WEB" || browserRe.test(p.id) || browserRe.test(p.name),
    );
  }, [providersData]);

  const meta = useMemo(() => STRATEGIES.find((s) => s.id === strategy) ?? null, [strategy]);

  const activeSessionIdRef = useRef<string | null>(null);
  activeSessionIdRef.current = recorderSession?.session_id ?? null;

  const statusRef = useRef<RunStatus>(status);
  statusRef.current = status;

  const resetRun = useCallback(() => {
    setStatus("idle");
    setPhase(null);
    setCases([]);
    setErrorMsg(null);
    setCompleteCount(null);
    setReviewNote(null);
    setRecorderSession(null);
  }, []);

  const handleClose = useCallback(() => {
    abortRef.current?.abort();
    abortRef.current = null;
    if (activeSessionIdRef.current && statusRef.current !== "done") {
      const sid = activeSessionIdRef.current;
      activeSessionIdRef.current = null;
      void cancelRecorderSession(sid).catch((err) => {
        console.debug("Failed to cancel recorder session:", err);
      });
    }
    onClose();
  }, [onClose]);

  useEffect(() => {
    return () => {
      if (activeSessionIdRef.current && statusRef.current !== "done") {
        const sid = activeSessionIdRef.current;
        activeSessionIdRef.current = null;
        void cancelRecorderSession(sid).catch(() => {});
      }
    };
  }, []);

  const invalidateCases = useCallback(() => {
    void queryClient.invalidateQueries({ queryKey: ["test-cases"] });
    void queryClient.invalidateQueries({ queryKey: ["suites", projectId] });
  }, [queryClient, projectId]);

  // --- 校验 --------------------------------------------------------
  const configValid = useMemo(() => {
    if (!suiteId) return false;
    switch (strategy) {
      case "prd":
        return aiEnabled && !prdIssue;
      case "openapi":
        return specMode === "url" ? specUrl.trim().length > 0 : specContent.trim().length > 0;
      case "crawler":
        return startUrl.trim().length > 0;
      case "recorder":
        return startUrl.trim().length > 0 && projectId !== null;
      default:
        return false;
    }
  }, [aiEnabled, prdIssue, strategy, suiteId, specMode, specUrl, specContent, startUrl, projectId]);

  // --- 流式生成器（PRD / OpenAPI / crawler） --------------------------
  const runStreaming = useCallback(async () => {
    resetRun();
    setStatus("running");
    const controller = new AbortController();
    abortRef.current = controller;

    const ids: string[] = [];
    const matchesRun = (e: GeneratorCompleteEvent) =>
      e.target_suite_id === suiteId && ids.length === e.cases_created &&
      new Set(ids).size === ids.length && ids.length === e.public_ids.length &&
      ids.every((id, index) => id === e.public_ids[index]);
    const handlers = {
      onProgress: (e: { phase: string }) => setPhase(e.phase),
      onCase: (e: GeneratorCaseEvent) => {
        ids.push(e.public_id);
        setCases((prev) => [...prev, e]);
      },
      onComplete: (e: GeneratorCompleteEvent) => {
        if (strategy === "prd" && (e.cases_created === 0 || !matchesRun(e))) {
          setStatus("error");
          setErrorMsg(t(e.cases_created === 0 ? "gen.none" : "gen.mismatch"));
          invalidateCases();
          return;
        }
        if (strategy === "prd") {
          setReviewNote(e.coverage?.status === "matched"
            ? t("gen.review", { total: e.coverage.matched.length, attempts: e.coverage.attempts })
            : t("gen.notAssessed"));
        }
        setStatus("done");
        setCompleteCount(e.cases_created);
        invalidateCases();
      },
      onError: (e: GeneratorErrorEvent) => {
        setStatus("error");
        let message = e.message;
        if (strategy === "prd" && e.partial?.coverage) {
          const missing = e.partial.coverage.missing.map((name) => {
            const number = /^item_(\d+)$/.exec(name)?.[1];
            return number ? t("gen.item", { number }) : t("gen.check." + name, { defaultValue: name });
          });
          const reason = e.reason === "PROVIDER_UNAVAILABLE" ? t("gen.repairUnavailable")
            : e.reason === "CASE_LIMIT" ? t("gen.caseLimit") : "";
          message = matchesRun(e.partial)
            ? reason + t("gen.gaps", { total: ids.length, missing: missing.join(i18n.language === "en" ? ", " : "、") })
            : t("gen.mismatch");
        } else if (e.code === "INVALID_STREAM") message = t("gen.invalid");
        else if (e.code === "INCOMPLETE_STREAM") message = t("gen.incomplete");
        else if (i18n.language === "en" && e.code === "GENERATION_FAILED" && e.reason) {
          const path = e.message.match(/cases(?:\[\d+\]|\.\w+)*$/)?.[0];
          message = t("gen.badModel", { reason: e.reason }) + (path ? " " + path : "");
        }
        setErrorMsg(message || t("gen.failed"));
        invalidateCases();
      },
    };

    try {
      if (strategy === "prd" && aiEnabled) {
        await generatePrd(
          { target_suite_id: suiteId, prd_text: prdText.trim(), max_cases: 20, default_target_kind: "CUSTOM" },
          handlers,
          controller.signal,
        );
      } else if (strategy === "openapi") {
        await generateOpenApi(
          {
            target_suite_id: suiteId,
            ...(specMode === "url" ? { spec_url: specUrl } : { spec_content: specContent }),
          },
          handlers,
          controller.signal,
        );
      } else if (strategy === "crawler") {
        await generateCrawler(
          {
            target_suite_id: suiteId,
            start_url: startUrl,
            options: {
              max_depth: maxDepth,
              max_pages: maxPages,
              same_origin_only: true,
              faker_locale: "en_US",
              include_form_cases: true,
            },
          },
          handlers,
          controller.signal,
        );
      }
    } catch (err) {
      if (controller.signal.aborted) return;
      setStatus("error");
      setErrorMsg(strategy === "prd" ? t("gen.incomplete") : err instanceof Error ? err.message : t("gen.failed"));
      invalidateCases();
    }
  }, [
    t,
    i18n.language,
    resetRun,
    aiEnabled,
    prdText,
    strategy,
    suiteId,
    specMode,
    specUrl,
    specContent,
    startUrl,
    maxDepth,
    maxPages,
    invalidateCases,
  ]);

  // --- 录制器：开始会话 ------------------------------------------
  const runRecorderStart = useCallback(async () => {
    if (projectId === null) return;
    resetRun();
    setStatus("running");
    try {
      const session = await startRecorderSession({
        project_id: projectId,
        start_url: startUrl,
        mcp_provider: mcpProvider || "playwright-mcp",
      });
      setRecorderSession(session);
      setStatus("idle");
    } catch (err) {
      setStatus("error");
      setErrorMsg(err instanceof ApiError ? err.message : "Could not start recorder");
    }
  }, [projectId, resetRun, startUrl, mcpProvider]);

  const runRecorderFinalize = useCallback(
    async (customEvents?: RecorderCapturedEvent[]) => {
      if (recorderSession === null) return;
      setStatus("running");
      try {
        await finalizeRecorderSession(recorderSession.session_id, {
          target_suite_id: suiteId,
          name: caseName,
          priority: "P2",
          ...(customEvents && customEvents.length > 0
            ? { events: customEvents as unknown as Record<string, unknown>[] }
            : {}),
        });
        setStatus("done");
        setCompleteCount(1);
        invalidateCases();
      } catch (err) {
        setStatus("error");
        setErrorMsg(err instanceof ApiError ? err.message : "Could not finalize recording");
      }
    },
    [recorderSession, suiteId, caseName, invalidateCases],
  );

  const handleRecorderFinalized = useCallback(() => {
    setStatus("done");
    setCompleteCount(1);
    invalidateCases();
  }, [invalidateCases]);

  const goRun = useCallback(() => {
    if (!configValid) return;
    setStep("run");
    if (strategy === "openapi" || strategy === "crawler" || strategy === "prd") {
      void runStreaming();
    } else if (strategy === "recorder") {
      void runRecorderStart();
    }
  }, [configValid, strategy, runStreaming, runRecorderStart]);

  // --- 渲染辅助函数 ----------------------------------------------------
  const stepIndex = step === "select" ? 1 : step === "configure" ? 2 : 3;

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (!next) handleClose();
      }}
    >
      <DialogContent
        data-testid="generate-modal"
        className="border border-border bg-bg-elev-1 sm:max-w-230 max-h-[90vh] flex flex-col overflow-hidden"
      >
        <DialogHeader className="shrink-0">
          <div className="flex items-center justify-between gap-3 pr-6">
            <DialogTitle className="text-fg-1">{t("gen.title")}</DialogTitle>
            <span className="font-mono text-[11px] text-fg-4" data-testid="gen-step-indicator">
              {t("gen.step", { number: stepIndex })}
            </span>
          </div>
          <DialogDescription className="text-fg-3">
            {t("gen.description")}
          </DialogDescription>
        </DialogHeader>

        {/* 步骤 1：选择策略 */}
        {step === "select" ? (
          <div className="flex flex-col gap-3 flex-1 overflow-y-auto min-h-0 pr-1" data-testid="gen-select-step">
            <div className="grid grid-cols-2 gap-2">
              {STRATEGIES.map((s) => {
                const Icon = s.icon;
                const active = strategy === s.id;
                return (
                  <button
                    key={s.id}
                    type="button"
                    disabled={s.id === "prd" && !aiEnabled}
                    data-testid={`gen-strategy-${s.id}`}
                    data-active={active ? "true" : "false"}
                    onClick={() => {
                      setStrategy(s.id);
                    }}
                    className={cn(
                      "flex flex-col gap-1.5 rounded-md border border-border bg-bg-elev-2 p-3 text-left hover:border-fg-4",
                      active && "border-accent bg-accent/10",
                    )}
                  >
                    <Icon className="h-4 w-4 text-fg-1" aria-hidden="true" />
                    <span className="text-[12.5px] font-medium text-fg-1">{t(s.label)}</span>
                    <span className="text-[11px] leading-snug text-fg-4">{t(s.description)}</span>
                    <McpPill name={s.mcp} />
                  </button>
                );
              })}
            </div>
          </div>
        ) : null}

        {/* 步骤 2：配置来源 */}
        {step === "configure" && meta ? (
          <div className="flex flex-col gap-3 flex-1 overflow-y-auto min-h-0 pr-1" data-testid="gen-configure-step">
            <div className="flex items-center gap-2 text-[12px] text-fg-3">
              <meta.icon className="h-4 w-4 text-fg-1" aria-hidden="true" />
              <span className="font-medium text-fg-1">{t(meta.label)}</span>
              <span className="text-fg-5">·</span>
              <McpPill name={meta.mcp} />
            </div>

            <div className="flex flex-col gap-1.5">
              <Label htmlFor="gen-suite" className="text-[11px] text-fg-4">
                {t("gen.suite")}
              </Label>
              <select
                id="gen-suite"
                data-testid="gen-suite-select"
                value={suiteId}
                onChange={(e) => {
                  setSuiteId(e.target.value);
                }}
                className="h-9 rounded-md border border-border bg-bg-elev-1 px-2 text-[12.5px] text-fg-1 focus:outline-none focus:ring-1 focus:ring-accent/40"
              >
                {suites.length === 0 ? (
                  <option value="">{t("gen.noSuite")}</option>
                ) : null}
                {suites.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.name}
                  </option>
                ))}
              </select>
            </div>

            {strategy === "prd" && (
              <Gated feature="ai_generation" fallback={<p role="alert">{t("cases.verify")}</p>}>
                <Label htmlFor="gen-prd">{t("gen.prdLabel")}</Label>
                <textarea
                  id="gen-prd"
                  data-testid="gen-prd-text"
                  rows={8}
                  value={prdText}
                  onChange={(e) => setPrdText(e.target.value)}
                  aria-describedby={prdIssue ? "gen-prd-help" : undefined}
                  aria-invalid={!!prdText && !!prdIssue}
                  placeholder={t("gen.placeholder")}
                  className="w-full rounded-md border border-border bg-bg-base p-3 text-sm text-fg-1"
                />
                <p className="text-[12px] text-fg-3">{t("gen.checklistHelp")}</p>
                {prdIssue && (
                  <p id="gen-prd-help" className="text-[12px] text-fg-3" aria-live="polite">{prdIssue}</p>
                )}
              </Gated>
            )}
            {strategy === "openapi" ? (
              <div className="flex flex-col gap-2">
                <div className="flex items-center gap-2 text-[11px]">
                  <button
                    type="button"
                    data-testid="gen-openapi-mode-url"
                    data-active={specMode === "url" ? "true" : "false"}
                    onClick={() => {
                      setSpecMode("url");
                    }}
                    className={cn(
                      "rounded-md px-2 py-1 text-fg-3 hover:bg-bg-elev-2",
                      specMode === "url" && "bg-bg-elev-2 text-fg-1",
                    )}
                  >
                    规范 URL
                  </button>
                  <button
                    type="button"
                    data-testid="gen-openapi-mode-paste"
                    data-active={specMode === "paste" ? "true" : "false"}
                    onClick={() => {
                      setSpecMode("paste");
                    }}
                    className={cn(
                      "rounded-md px-2 py-1 text-fg-3 hover:bg-bg-elev-2",
                      specMode === "paste" && "bg-bg-elev-2 text-fg-1",
                    )}
                  >
                    粘贴规范
                  </button>
                </div>
                {specMode === "url" ? (
                  <Input
                    data-testid="gen-openapi-url"
                    placeholder="https://api.example.com/openapi.json"
                    value={specUrl}
                    onChange={(e) => {
                      setSpecUrl(e.target.value);
                    }}
                  />
                ) : (
                  <textarea
                    data-testid="gen-openapi-spec"
                    placeholder="粘贴 OpenAPI 3.0 JSON 或 YAML…"
                    value={specContent}
                    onChange={(e) => {
                      setSpecContent(e.target.value);
                    }}
                    rows={6}
                    className="rounded-md border border-border bg-bg-elev-1 p-2 font-mono text-[11.5px] text-fg-1 focus:outline-none focus:ring-1 focus:ring-accent/40"
                  />
                )}
              </div>
            ) : null}

            {strategy === "crawler" ? (
              <div className="flex flex-col gap-2">
                <Input
                  data-testid="gen-crawler-url"
                  placeholder="https://app.example.com"
                  value={startUrl}
                  onChange={(e) => {
                    setStartUrl(e.target.value);
                  }}
                />
                <div className="grid grid-cols-2 gap-2">
                  <div className="flex flex-col gap-1">
                    <Label htmlFor="gen-depth" className="text-[11px] text-fg-4">
                      最大深度（1–5）
                    </Label>
                    <Input
                      id="gen-depth"
                      data-testid="gen-crawler-depth"
                      type="number"
                      min={1}
                      max={5}
                      value={maxDepth}
                      onChange={(e) => {
                        setMaxDepth(Number(e.target.value));
                      }}
                    />
                  </div>
                  <div className="flex flex-col gap-1">
                    <Label htmlFor="gen-pages" className="text-[11px] text-fg-4">
                      最大页面数（1–200）
                    </Label>
                    <Input
                      id="gen-pages"
                      data-testid="gen-crawler-pages"
                      type="number"
                      min={1}
                      max={200}
                      value={maxPages}
                      onChange={(e) => {
                        setMaxPages(Number(e.target.value));
                      }}
                    />
                  </div>
                </div>
              </div>
            ) : null}

            {strategy === "recorder" ? (
              <div className="flex flex-col gap-3">
                <div className="flex flex-col gap-1">
                  <Label htmlFor="gen-recorder-url" className="text-[11px] text-fg-4">
                    目标应用 URL
                  </Label>
                  <Input
                    id="gen-recorder-url"
                    data-testid="gen-recorder-url"
                    placeholder="https://app.example.com/login"
                    value={startUrl}
                    onChange={(e) => {
                      setStartUrl(e.target.value);
                    }}
                  />
                  <span className="text-[10.5px] text-fg-4">
                    开始录制时在浏览器中打开的初始地址。
                  </span>
                </div>
                <div className="flex flex-col gap-1">
                  <Label htmlFor="gen-name" className="text-[11px] text-fg-4">
                    测试用例名称
                  </Label>
                  <Input
                    id="gen-name"
                    data-testid="gen-recorder-name"
                    placeholder="例如：使用有效凭据登录"
                    value={caseName}
                    onChange={(e) => {
                      setCaseName(e.target.value);
                    }}
                  />
                  <span className="text-[10.5px] text-fg-4">
                    完成录制后保存到测试集时使用的测试用例名称。
                  </span>
                </div>
                <div className="flex flex-col gap-1">
                  <Label htmlFor="gen-recorder-mcp" className="text-[11px] text-fg-4">
                    浏览器录制模式 / 提供方
                  </Label>
                  <select
                    id="gen-recorder-mcp"
                    data-testid="gen-recorder-mcp-select"
                    value={mcpProvider}
                    onChange={(e) => {
                      setMcpProvider(e.target.value);
                    }}
                    className="h-9 rounded-md border border-border bg-bg-elev-1 px-2.5 text-[12.5px] text-fg-1 focus:outline-none focus:ring-1 focus:ring-accent/40"
                  >
                    {browserProviders.length === 0 ? (
                      <option value="playwright-mcp">原生有头 Chrome（桌面窗口）</option>
                    ) : (
                      <>
                        <option value="playwright-mcp">原生有头 Chrome（桌面窗口）</option>
                        {browserProviders.map((p) => (
                          <option key={p.id} value={p.id}>
                            {p.name} ({p.id})
                          </option>
                        ))}
                      </>
                    )}
                  </select>
                  <span className="text-[10.5px] text-fg-4">
                    原生 Chrome 直接在你的桌面打开，无代理延迟，并完整捕获 CDP 事件。
                  </span>
                </div>
                {projectId === null ? (
                  <p className="text-[11px] text-amber">
                    录制前请先选择一个活跃项目。
                  </p>
                ) : null}
              </div>
            ) : null}
          </div>
        ) : null}

        {/* 步骤 3：执行 / 复审 */}
        {step === "run" && meta ? (
          <div className="flex flex-col gap-3 flex-1 overflow-y-auto min-h-0 pr-1" data-testid="gen-run-step">
            {strategy === "recorder" ? (
              <RecorderRunPanel
                session={recorderSession}
                status={status}
                caseName={caseName}
                startUrl={startUrl}
                completed={completeCount !== null}
                errorMsg={errorMsg}
                mcpProvider={mcpProvider}
                onStart={() => void runRecorderStart()}
                onFinalized={handleRecorderFinalized}
                onFinalize={(customEvents) => void runRecorderFinalize(customEvents)}
              />
            ) : (
              <>
                {status === "running" ? (
                  <div
                    data-testid="gen-progress"
                    className="flex items-center gap-2 text-[12px] text-fg-3"
                  >
                    <Loader2 className="h-3.5 w-3.5 animate-spin text-accent" aria-hidden="true" />
                    {phase && strategy !== "prd" ? t("gen.progress", { phase }) : t("gen.running")}
                  </div>
                ) : null}

                <ul
                  className="flex max-h-70 flex-col gap-1 overflow-y-auto"
                  data-testid="gen-case-list"
                >
                  {cases.map((c) => (
                    <li
                      key={c.public_id}
                      data-testid="gen-case-row"
                      className="flex items-center gap-2 rounded-md border border-border bg-bg-elev-2 px-2 py-1.5 text-[12px]"
                    >
                      <span className="shrink-0 font-mono text-[11px] text-fg-4">
                        {c.public_id}
                      </span>
                      <span className="min-w-0 flex-1 truncate text-fg-1">{c.name}</span>
                      {c.case_kind ? (
                        <span className="shrink-0 rounded border border-border px-1 font-mono text-[10px] text-fg-4">
                          {c.case_kind}
                        </span>
                      ) : null}
                    </li>
                  ))}
                </ul>

                {status === "done" ? (
                  <div
                    data-testid="gen-complete"
                    className="flex items-center gap-2 rounded-md border border-accent/40 bg-accent/10 px-3 py-2 text-[12px] text-fg-1"
                  >
                    <Check className="h-4 w-4 text-accent" aria-hidden="true" />
                    {t("gen.complete", { total: completeCount ?? cases.length })}
                  </div>
                ) : null}
                {status === "done" && strategy === "prd" && reviewNote ? (
                  <p data-testid="gen-prd-review" className="text-[12px] text-fg-3">{reviewNote}</p>
                ) : null}

                {status === "error" ? (
                  <div
                    data-testid="gen-error"
                    role="alert"
                    className="rounded-md border border-red/40 bg-red/10 px-3 py-2 text-[12px] text-red"
                  >
                    {errorMsg ?? t("gen.failed")}
                  </div>
                ) : null}
              </>
            )}
          </div>
        ) : null}

        {/* 页脚 */}
        <div className="flex items-center justify-between gap-2 border-t border-border pt-3 shrink-0 mt-auto">
          <div>
            {step !== "select" && status !== "running" ? (
              <Button
                type="button"
                size="sm"
                variant="ghost"
                data-testid="gen-back"
                onClick={() => {
                  if (step === "run") {
                    if (activeSessionIdRef.current && statusRef.current !== "done") {
                      const sid = activeSessionIdRef.current;
                      activeSessionIdRef.current = null;
                      void cancelRecorderSession(sid).catch(() => {});
                    }
                    resetRun();
                    setStep("configure");
                  } else {
                    setStep("select");
                  }
                }}
              >
                {t("gen.back")}
              </Button>
            ) : null}
          </div>
          <div className="flex items-center gap-2">
            <Button
              type="button"
              size="sm"
              variant="outline"
              data-testid="gen-cancel"
              onClick={handleClose}
            >
              {t(status === "done" ? "gen.close" : "gen.cancel")}
            </Button>
            {step === "select" ? (
              <Button
                type="button"
                size="sm"
                data-testid="gen-next"
                disabled={strategy === null}
                onClick={() => {
                  setStep("configure");
                }}
              >
                {t("gen.next")}
              </Button>
            ) : null}
            {step === "configure" ? (
              <Button
                type="button"
                size="sm"
                data-testid="gen-run-btn"
                disabled={!configValid}
                onClick={goRun}
              >
                {t(strategy === "recorder" ? "gen.record" : "cases.generate")}
              </Button>
            ) : null}
            {step === "run" && status === "done" ? (
              <Button type="button" size="sm" data-testid="gen-done" onClick={handleClose}>
                {t("gen.done")}
              </Button>
            ) : null}
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}

// 用于合并连续冗余动作的辅助函数（例如重复导航、快速连点、输入或同选择器上的点击+输入）
function coalesceEvents(eventList: RecorderCapturedEvent[]): RecorderCapturedEvent[] {
  const coalesced: RecorderCapturedEvent[] = [];
  for (const evt of eventList) {
    if (evt.kind === "type" && (!evt.text || evt.text.trim() === "")) {
      continue;
    }
    // 过滤掉 root body 或 html 上的意外背景点击
    if (evt.kind === "click" && (evt.selector === "body" || evt.selector === "html")) {
      continue;
    }
    if (!coalesced.length) {
      coalesced.push(evt);
      continue;
    }
    const prev = coalesced[coalesced.length - 1];
    // 对连续跳转到同一 URL 的导航去重
    if (prev && prev.kind === "navigate" && evt.kind === "navigate" && prev.url === evt.url) {
      continue;
    }
    // 丢弃紧跟链接/按钮或下拉点击之后的冗余 navigate 事件
    if (prev && (prev.kind === "click" || prev.kind === "select") && evt.kind === "navigate") {
      continue;
    }
    // 仅在同选择器上连续重复点击处于微防抖窗口（< 200ms）内时去重
    // 过滤硬件双击抖动，同时不丢弃有意的快速点击
    if (
      prev &&
      prev.kind === "click" &&
      evt.kind === "click" &&
      prev.selector === evt.selector
    ) {
      if (prev.timestamp && evt.timestamp) {
        const diff = Math.abs(new Date(evt.timestamp).getTime() - new Date(prev.timestamp).getTime());
        if (diff < 200) continue;
      }
    }
    if (prev && prev.kind === "type" && evt.kind === "type" && prev.selector === evt.selector) {
      coalesced[coalesced.length - 1] = evt;
      continue;
    }
    if (prev && prev.kind === "click" && evt.kind === "type" && prev.selector === evt.selector) {
      coalesced[coalesced.length - 1] = evt;
      continue;
    }
    // 对同一选择器上连续重复的 solve_captcha 去重
    if (
      prev &&
      prev.kind === "solve_captcha" &&
      evt.kind === "solve_captcha" &&
      prev.selector === evt.selector
    ) {
      coalesced[coalesced.length - 1] = evt;
      continue;
    }
    // 丢弃紧跟在 solve_captcha 之后对验证码图片的点击（刷新尝试）
    if (
      prev &&
      prev.kind === "solve_captcha" &&
      evt.kind === "click" &&
      prev.selector === evt.selector
    ) {
      continue;
    }
    // 丢弃紧邻 solve_captcha 之前对验证码图片的点击（解前刷新）
    if (
      prev &&
      prev.kind === "click" &&
      evt.kind === "solve_captcha" &&
      prev.selector === evt.selector
    ) {
      coalesced[coalesced.length - 1] = evt;
      continue;
    }
    coalesced.push(evt);
  }
  return coalesced;
}

// ---------------------------------------------------------------------------
// 录制器子面板 —— 开始 → 实时会话 → 定稿。
// ---------------------------------------------------------------------------

function RecorderRunPanel({
  session,
  status,
  caseName,
  startUrl,
  completed,
  errorMsg,
  onStart,
  onFinalize,
  onFinalized,
}: {
  session: RecorderSessionStartResponse | null;
  status: RunStatus;
  caseName: string;
  startUrl: string;
  completed: boolean;
  errorMsg?: string | null;
  mcpProvider?: string;
  onStart: () => void;
  onFinalized: () => void;
  onFinalize: (customEvents: RecorderCapturedEvent[]) => void;
}): React.ReactElement {
  const [events, setEvents] = useState<RecorderCapturedEvent[]>([]);
  const [userHasEdited, setUserHasEdited] = useState(false);
  const [editingIdx, setEditingIdx] = useState<number | null>(null);
  const [editDraft, setEditDraft] = useState<RecorderCapturedEvent | null>(null);
  const [browserClosed, setBrowserClosed] = useState(false);
  const [hudFinished, setHudFinished] = useState(false);
  const [resuming, setResuming] = useState(false);

  // 跟踪从服务端收到的事件数量，以便做增量合并
  // 即使用户编辑、删除或重排已录制的步骤之后也成立。
  const lastServerCountRef = useRef(0);
  const userHasEditedRef = useRef(userHasEdited);
  userHasEditedRef.current = userHasEdited;

  useEffect(() => {
    // 即使 userHasEdited 为 true 也持续轮询，以便新采集到的动作
    // 浏览器来的仍能无中断地流式进入步骤列表。
    if (!session || completed || status !== "idle") return;

    let cancelled = false;
    const fetchEvents = async () => {
      try {
        const detail = await getRecorderSession(session.session_id);
        if (cancelled) return;

        // 会话是否直接从后端定稿
        if (detail.status === "finalized" && !completed) {
          onFinalized();
          return;
        }

        // 检测有头浏览器窗口关闭或 HUD 定稿
        if (detail.status === "active") {
          if (detail.hud_finished) {
            setBrowserClosed(true);
            setHudFinished(true);
          } else if (detail.is_headed_active === false) {
            setBrowserClosed(true);
          } else if (detail.is_headed_active === true) {
            setBrowserClosed(false);
            setHudFinished(false);
          }
        }

        if (detail.captured_events) {
          const rawEvents = detail.captured_events ?? [];
          const currentServerCount = rawEvents.length;

          if (detail.hud_finished) {
            // HUD 定稿之后，服务端捕获的 captured_events 就是来自 HUD 的、已定稿并编辑过的步骤！
            // 我们直接同步它们，不重新插入导航步骤，也不执行破坏性的合并。
            lastServerCountRef.current = currentServerCount;
            setEvents(rawEvents);
          } else if (!userHasEditedRef.current) {
            // 从服务端全量同步
            const firstEvent = rawEvents[0];
            const hasNav = Boolean(
              firstEvent &&
                firstEvent.kind === "navigate" &&
                firstEvent.url &&
                !firstEvent.url.startsWith("about:"),
            );
            const targetUrl = startUrl.startsWith("http") ? startUrl : `https://${startUrl}`;
            const initialEvents =
              !hasNav && startUrl
                ? [
                    {
                      kind: "navigate" as const,
                      url: targetUrl,
                      timestamp: new Date().toISOString(),
                    },
                    ...rawEvents,
                  ]
                : rawEvents;

            lastServerCountRef.current = currentServerCount;
            setEvents(coalesceEvents(initialEvents));
          } else {
            // 用户已修改步骤。如果浏览器传来了新的动作，
            // 只对新增录制的事件做增量追加与合并。
            if (currentServerCount > lastServerCountRef.current) {
              const newRaw = rawEvents.slice(lastServerCountRef.current);
              lastServerCountRef.current = currentServerCount;
              setEvents((prev) => coalesceEvents([...prev, ...newRaw]));
            }
          }
        }
      } catch {
        // 录制期间静默容忍轮询错误
      }
    };

    void fetchEvents();
    const interval = setInterval(fetchEvents, 500);

    return () => {
      cancelled = true;
      clearInterval(interval);
    };
  }, [session, completed, status, startUrl, onFinalized]);

  const handleResumeBrowser = async () => {
    if (!session || resuming) return;
    setResuming(true);
    try {
      await resumeRecorderSession(session.session_id);
      setBrowserClosed(false);
      setHudFinished(false);
    } catch (err) {
      console.error("Failed to resume browser session:", err);
    } finally {
      setResuming(false);
    }
  };

  const markUserEdited = () => {
    setUserHasEdited(true);
    userHasEditedRef.current = true;
  };

  const handleDeleteStep = (idx: number) => {
    markUserEdited();
    setEvents((prev) => {
      const nextEvents = prev.filter((_, i) => i !== idx);
      lastServerCountRef.current = nextEvents.length;
      if (session) {
        void syncRecorderSession(session.session_id, nextEvents).catch((err) => {
          console.debug("Failed to sync deleted step to server:", err);
        });
      }
      return nextEvents;
    });
    if (editingIdx === idx) {
      setEditingIdx(null);
      setEditDraft(null);
    } else if (editingIdx !== null && editingIdx > idx) {
      setEditingIdx(editingIdx - 1);
    }
  };

  const handleStartEdit = (idx: number) => {
    const target = events[idx];
    if (!target) return;
    setEditingIdx(idx);
    setEditDraft({ ...target });
  };

  const handleSaveEdit = (idx: number) => {
    if (!editDraft) return;
    markUserEdited();
    setEvents((prev) => {
      const next = [...prev];
      next[idx] = editDraft;
      if (session) {
        void syncRecorderSession(session.session_id, next).catch((err) => {
          console.debug("Failed to sync edited step to server:", err);
        });
      }
      return next;
    });
    setEditingIdx(null);
    setEditDraft(null);
  };

  const handleCancelEdit = () => {
    setEditingIdx(null);
    setEditDraft(null);
  };

  const handleMoveStep = (idx: number, direction: "up" | "down") => {
    const targetIdx = direction === "up" ? idx - 1 : idx + 1;
    if (targetIdx < 0 || targetIdx >= events.length) return;
    markUserEdited();
    setEvents((prev) => {
      const next = [...prev];
      const moved = next[idx];
      if (!moved) return prev;
      next.splice(idx, 1);
      next.splice(targetIdx, 0, moved);
      if (session) {
        void syncRecorderSession(session.session_id, next).catch((err) => {
          console.debug("Failed to sync moved step to server:", err);
        });
      }
      return next;
    });
    if (editingIdx === idx) {
      setEditingIdx(targetIdx);
    }
  };

  const handleAddStep = () => {
    markUserEdited();
    const newStep: RecorderCapturedEvent = {
      kind: "click",
      selector: "",
      timestamp: new Date().toISOString(),
    };
    const nextIdx = events.length;
    setEvents((prev) => [...prev, newStep]);
    setEditingIdx(nextIdx);
    setEditDraft(newStep);
  };

  const handleCleanNoise = () => {
    if (events.length <= 1) return;
    const cleaned = coalesceEvents(events);
    userHasEditedRef.current = true;
    setUserHasEdited(true);
    setEvents(cleaned);
    lastServerCountRef.current = cleaned.length;
    if (session) {
      void syncRecorderSession(session.session_id, cleaned).catch((err) => {
        console.debug("Failed to sync cleaned events to server:", err);
      });
    }
  };

  const handleResetToBrowser = async () => {
    if (!session) return;
    setUserHasEdited(false);
    userHasEditedRef.current = false;
    lastServerCountRef.current = 0;
    setEditingIdx(null);
    setEditDraft(null);
    try {
      const detail = await getRecorderSession(session.session_id);
      const rawEvents = detail.captured_events ?? [];
      lastServerCountRef.current = rawEvents.length;
      const firstEvent = rawEvents[0];
      const hasNav = Boolean(
        firstEvent &&
          firstEvent.kind === "navigate" &&
          firstEvent.url &&
          !firstEvent.url.startsWith("about:"),
      );
      const targetUrl = startUrl.startsWith("http") ? startUrl : `https://${startUrl}`;
      const initialEvents =
        !hasNav && startUrl
          ? [
              {
                kind: "navigate" as const,
                url: targetUrl,
                timestamp: new Date().toISOString(),
              },
              ...rawEvents,
            ]
          : rawEvents;
      setEvents(coalesceEvents(initialEvents));
    } catch {
      // 忽略
    }
  };

  if (completed) {
    return (
      <div
        data-testid="gen-complete"
        className="flex items-center gap-2 rounded-md border border-accent/40 bg-accent/10 px-3 py-2 text-[12px] text-fg-1"
      >
        <Check className="h-4 w-4 text-accent" aria-hidden="true" />
        录制内容已保存为该测试集中的草稿用例。
      </div>
    );
  }

  if (session === null) {
    return (
      <div className="flex flex-col gap-3" data-testid="gen-recorder-start-panel">
        {status === "running" ? (
          <div
            data-testid="gen-recorder-loading"
            className="flex items-center gap-3 rounded-md border border-accent/30 bg-accent/10 p-3 text-[12px] text-fg-1"
          >
            <Loader2 className="h-4 w-4 animate-spin text-accent shrink-0" aria-hidden="true" />
            <div className="flex flex-col gap-0.5">
              <span className="font-medium text-fg-1">正在唤起浏览器会话…</span>
              <span className="text-[11px] text-fg-3">
                正在启动带原生 CDP 事件桥接的 Chrome，浏览器窗口稍后出现。
              </span>
            </div>
          </div>
        ) : (
          <p className="text-[12px] text-fg-3">
            打开一个实时浏览器会话。与页面交互（点击、输入、跳转），按需复核并编辑
            捕获的步骤，然后定稿为测试用例。
          </p>
        )}
        <Button
          type="button"
          size="sm"
          data-testid="gen-recorder-start"
          disabled={status === "running"}
          onClick={onStart}
          className="self-start"
        >
          {status === "running" ? "打开中…" : "打开录制会话"}
        </Button>
        {status === "error" ? (
          <div data-testid="gen-error" className="rounded-md border border-red/40 bg-red/10 px-3 py-2 text-[12px] text-red">
            {errorMsg ?? "无法启动录制器。"}
          </div>
        ) : null}
      </div>
    );
  }


  return (
    <div className="flex flex-col gap-3 min-w-0" data-testid="gen-recorder-live-panel">
      <div className="flex items-center justify-between text-[12px] text-fg-3">
        <div className="flex items-center gap-2">
          {!browserClosed && (
            <CircleDot className="h-3.5 w-3.5 animate-pulse text-red" aria-hidden="true" />
          )}
          <span>
            {!browserClosed && "录制中 —— "}会话{" "}
            <span className="font-mono text-[11px] text-fg-4">{session.session_id}</span>
          </span>
        </div>
        <span
          className={cn(
            "rounded px-2 py-0.5 text-[11px] font-semibold",
            browserClosed ? "bg-bg-elev-2 text-fg-3" : "bg-red/10 text-red",
          )}
        >
          {events.length} 个步骤
        </span>
      </div>

      {browserClosed ? (
        hudFinished ? (
          <div
            data-testid="gen-recorder-resume-banner"
            className="flex flex-col gap-2.5 rounded-lg border border-emerald-500/40 bg-emerald-500/10 p-3 text-[12px] text-emerald-200"
          >
            <div className="flex items-center gap-2 font-medium text-emerald-300">
              <Check className="h-4 w-4 shrink-0 text-emerald-400" aria-hidden="true" />
              <span>浏览器录制已完成 —— 可复核</span>
            </div>
            <p className="text-[11px] text-fg-3">
              已捕获并安全保存 {events.length} 个步骤。可在下方复核或编辑测试步骤。
              可以直接定稿为测试用例；若还需捕获更多操作，也可以继续录制。
            </p>
            <div className="flex items-center gap-2 pt-1 flex-wrap">
              <Button
                type="button"
                size="sm"
                data-testid="recorder-finalize-btn"
                onClick={() => onFinalize(events)}
                className="gap-1.5 bg-emerald-600 hover:bg-emerald-500 text-white font-medium"
              >
                <Check className="h-3.5 w-3.5" />
                定稿 → 创建用例（{events.length}）
              </Button>
              <Button
                type="button"
                size="sm"
                variant="outline"
                data-testid="recorder-resume-btn"
                disabled={resuming}
                onClick={() => void handleResumeBrowser()}
                className="gap-1.5 border-emerald-500/40 text-emerald-300 hover:bg-emerald-500/10"
              >
                {resuming ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />}
                {resuming ? "正在重新打开浏览器…" : "+ 继续录制"}
              </Button>
            </div>
          </div>
        ) : (
          <div
            data-testid="gen-recorder-resume-banner"
            className="flex flex-col gap-2.5 rounded-lg border border-amber-500/40 bg-amber-500/10 p-3 text-[12px] text-amber-200"
          >
            <div className="flex items-center gap-2 font-medium text-amber-300">
              <AlertTriangle className="h-4 w-4 shrink-0 text-amber-400" aria-hidden="true" />
              <span>浏览器窗口已断开 / 关闭</span>
            </div>
            <p className="text-[11px] text-fg-3">
              目前已捕获的 {events.length} 个操作已安全保留。
              可以重新打开浏览器，从最后停留的页面继续录制；也可以现在定稿为测试用例。
            </p>
            <div className="flex items-center gap-2 pt-1 flex-wrap">
              <Button
                type="button"
                size="sm"
                data-testid="recorder-resume-btn"
                disabled={resuming}
                onClick={() => void handleResumeBrowser()}
                className="gap-1.5 bg-amber-600 hover:bg-amber-500 text-white font-medium"
              >
                {resuming ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />}
                {resuming ? "正在重新打开浏览器…" : "重新打开并继续录制"}
              </Button>
              <Button
                type="button"
                size="sm"
                variant="outline"
                data-testid="recorder-finalize-btn"
                onClick={() => onFinalize(events)}
                className="gap-1.5"
              >
                <Check className="h-3.5 w-3.5 text-accent" />
                立即定稿（{events.length}）
              </Button>
            </div>
          </div>
        )
      ) : session.is_headed ? (
        <div
          data-testid="gen-recorder-headed-banner"
          className="flex items-center gap-2.5 rounded-md border border-emerald-500/30 bg-emerald-500/10 px-3 py-2 text-[12px] text-emerald-400"
        >
          <span className="relative flex h-2.5 w-2.5 shrink-0">
            <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-emerald-400 opacity-75"></span>
            <span className="relative inline-flex rounded-full h-2.5 w-2.5 bg-emerald-500"></span>
          </span>
          <div className="flex-1">
            <strong>原生浏览器窗口已激活：</strong>在已打开的 Chrome 窗口中直接与目标站点交互。点击、输入与页面跳转都会实时捕获并显示在下方。
          </div>
        </div>
      ) : (
        <p className="text-[11px] text-fg-4">
          Playwright Codegen 会话进行中。浏览器中的操作会被捕获为测试步骤。
        </p>
      )}

      <div className="flex items-center gap-2 flex-wrap">
        {startUrl ? (
          <a
            href={startUrl.startsWith("http") ? startUrl : `https://${startUrl}`}
            target="_blank"
            rel="noreferrer"
            data-testid="gen-recorder-target-link"
            className="text-[12px] text-fg-3 hover:text-fg-1 underline ml-auto"
            title="在新标签页中打开目标站点"
          >
            打开目标站点 ↗
          </a>
        ) : null}
      </div>

      {/* 捕获到的步骤列表，附带定稿前编辑器 */}
      <div className="flex flex-col gap-2 rounded-md border border-edge-subtle bg-bg-2 p-2.5 min-w-0">
        <div className="flex items-center justify-between gap-2 flex-wrap sm:flex-nowrap">
          <div className="flex items-center gap-2 min-w-0">
            <span className="text-[11px] font-medium text-fg-4 uppercase tracking-wider shrink-0">
              已捕获步骤（{events.length}）
            </span>
            {userHasEdited ? (
              <span
                data-testid="gen-recorder-customized-badge"
                className="rounded border border-amber/40 bg-amber/10 px-1.5 py-0.5 text-[10px] text-amber font-mono shrink-0"
              >
                已自定义（实时同步中）
              </span>
            ) : null}
          </div>
          <div className="flex items-center gap-1.5 shrink-0 ml-auto">
            {events.length > 2 ? (
              <Button
                type="button"
                size="xs"
                variant="ghost"
                data-testid="gen-recorder-clean-noise"
                onClick={handleCleanNoise}
                className="h-6 gap-1 text-[11px] text-fg-3 hover:text-accent"
                title="合并连续快速点击以及输入前的点击"
              >
                <Sparkles className="h-3 w-3 text-accent" />
                清理噪声
              </Button>
            ) : null}
            {userHasEdited ? (
              <Button
                type="button"
                size="xs"
                variant="ghost"
                data-testid="gen-recorder-reset-sync"
                onClick={() => void handleResetToBrowser()}
                className="h-6 gap-1 text-[11px] text-fg-3 hover:text-fg-1"
              >
                <RefreshCw className="h-3 w-3" />
                从浏览器重置
              </Button>
            ) : null}
            <Button
              type="button"
              size="xs"
              variant="outline"
              data-testid="gen-recorder-add-step"
              onClick={handleAddStep}
              className="h-6 gap-1 text-[11px]"
            >
              <Plus className="h-3 w-3" />
              新增步骤
            </Button>
          </div>
        </div>

        {events.length === 0 ? (
          <div className="flex flex-col items-center justify-center py-6 text-center gap-1.5">
            <div className="flex items-center gap-2 text-fg-3">
              <Compass className="h-4 w-4 animate-spin text-accent/80" />
              <span className="text-[12px] font-medium text-fg-2">正在监听浏览器交互…</span>
            </div>
            <p className="text-[11px] text-fg-4 max-w-sm">
              在浏览器窗口中跳转页面、点击元素或在表单中输入。捕获的事件会实时显示在这里。
            </p>
          </div>
        ) : (
          <div className="max-h-72 overflow-y-auto overflow-x-hidden space-y-1.5 pr-1 font-mono text-[11px]">
            {events.map((evt, idx) =>
              editingIdx === idx && editDraft ? (
                <div
                  key={`rec-edit-${idx}`}
                  data-testid={`gen-recorder-step-edit-${idx}`}
                  className="flex flex-col gap-2 rounded bg-bg-elev-2 p-2.5 border border-accent/40 text-fg-1 min-w-0"
                >
                  <div className="flex items-center justify-between">
                    <div className="flex items-center gap-2">
                      <span className="text-[11px] font-mono font-semibold text-accent">
                        步骤 {idx + 1}
                      </span>
                      <select
                        data-testid="gen-step-edit-kind"
                        value={editDraft.kind}
                        onChange={(e) =>
                          setEditDraft({
                            ...editDraft,
                            kind: e.target.value as "navigate" | "click" | "type" | "assert" | "select" | "upload",
                          })
                        }
                        className="h-6 rounded border border-border bg-bg-elev-1 px-1.5 font-mono text-[11px] text-fg-1 focus:outline-none focus:ring-1 focus:ring-accent/40"
                      >
                        <option value="navigate">打开页面</option>
                        <option value="click">点击</option>
                        <option value="type">输入</option>
                        <option value="select">下拉选择</option>
                        <option value="upload">上传</option>
                        <option value="solve_captcha">验证码</option>
                        <option value="assert">断言</option>
                      </select>
                    </div>
                  </div>

                  {editDraft.kind === "navigate" ? (
                    <div className="flex flex-col gap-1">
                      <Label className="text-[10.5px] text-fg-4">目标 URL</Label>
                      <Input
                        data-testid="gen-step-edit-url"
                        value={editDraft.url ?? ""}
                        placeholder="https://example.com"
                        onChange={(e) => setEditDraft({ ...editDraft, url: e.target.value })}
                        className="h-7 text-[11.5px]"
                      />
                    </div>
                  ) : null}

                  {editDraft.kind === "click" || editDraft.kind === "type" || editDraft.kind === "select" || editDraft.kind === "upload" ? (
                    <div className="flex flex-col gap-1">
                      <Label className="text-[10.5px] text-fg-4">CSS / 属性选择器</Label>
                      <Input
                        data-testid="gen-step-edit-selector"
                        value={editDraft.selector ?? ""}
                        placeholder='[data-test="username"] or button#login'
                        onChange={(e) => setEditDraft({ ...editDraft, selector: e.target.value })}
                        className="h-7 font-mono text-[11px]"
                      />
                    </div>
                  ) : null}

                  {editDraft.kind === "type" ? (
                    <div className="grid grid-cols-1 sm:grid-cols-3 gap-2 items-center">
                      <div className="col-span-2 flex flex-col gap-1">
                        <div className="flex items-center justify-between">
                          <Label className="text-[10.5px] text-fg-4">输入文本</Label>
                          <button
                            type="button"
                            data-testid="gen-step-make-variable"
                            onClick={() => {
                              const curr = editDraft.text ?? "";
                              if (curr) {
                                setEditDraft({ ...editDraft, text: toDynamicVariableTemplate(curr) });
                              }
                            }}
                            className="text-[10px] text-accent hover:underline flex items-center gap-0.5"
                          >
                            <Sparkles className="h-2.5 w-2.5" />
                            变量化
                          </button>
                        </div>
                        <Input
                          data-testid="gen-step-edit-text"
                          value={editDraft.text ?? ""}
                          placeholder="请输入值"
                          onChange={(e) => setEditDraft({ ...editDraft, text: e.target.value })}
                          className="h-7 text-[11.5px]"
                        />
                      </div>
                      <label className="flex items-center gap-1.5 text-[11px] text-fg-3 pt-3.5 cursor-pointer">
                        <input
                          data-testid="gen-step-edit-masked"
                          type="checkbox"
                          checked={Boolean(editDraft.masked)}
                          onChange={(e) => setEditDraft({ ...editDraft, masked: e.target.checked })}
                          className="rounded border-border text-accent"
                        />
                        <span>隐藏敏感值</span>
                      </label>
                      <div className="col-span-3">
                        <span className="text-[10px] text-fg-4">
                          {editDraft.masked
                            ? "已隐藏的敏感值以 {{password}} 保存，执行时从环境变量 DIVINE_PASSWORD 解析。取消勾选则以明文保存凭据。"
                            : "明文输入会直接存入测试用例，并在执行时使用。"}
                        </span>
                      </div>
                    </div>
                  ) : null}

                  {editDraft.kind === "select" ? (
                    <div className="flex flex-col gap-1">
                      <Label className="text-[10.5px] text-fg-4">选中项的值</Label>
                      <Input
                        value={editDraft.text ?? ""}
                        placeholder="选项值"
                        onChange={(e) => setEditDraft({ ...editDraft, text: e.target.value })}
                        className="h-7 text-[11.5px]"
                      />
                    </div>
                  ) : null}

                  {editDraft.kind === "upload" ? (
                    <div className="flex flex-col gap-1">
                      <Label className="text-[10.5px] text-fg-4">文件名 / 素材</Label>
                      <Input
                        value={editDraft.text ?? ""}
                        placeholder="例如：document.pdf"
                        onChange={(e) => setEditDraft({ ...editDraft, text: e.target.value })}
                        className="h-7 text-[11.5px]"
                      />
                    </div>
                  ) : null}

                  {editDraft.kind === "solve_captcha" ? (
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                      <div className="flex flex-col gap-1">
                        <Label className="text-[10.5px] text-fg-4">验证码图片选择器</Label>
                        <Input
                          data-testid="gen-step-edit-captcha-image"
                          value={editDraft.selector ?? ""}
                          placeholder="#img-captcha or img.captcha"
                          onChange={(e) => setEditDraft({ ...editDraft, selector: e.target.value })}
                          className="h-7 font-mono text-[11px]"
                        />
                      </div>
                      <div className="flex flex-col gap-1">
                        <Label className="text-[10.5px] text-fg-4">验证码输入框选择器</Label>
                        <Input
                          data-testid="gen-step-edit-captcha-input"
                          value={String((editDraft.data as { input_selector?: string })?.input_selector ?? "")}
                          placeholder="#captcha or input[name='captcha']"
                          onChange={(e) =>
                            setEditDraft({
                              ...editDraft,
                              data: {
                                ...((editDraft.data as Record<string, unknown>) ?? {}),
                                input_selector: e.target.value,
                              },
                            })
                          }
                          className="h-7 font-mono text-[11px]"
                        />
                      </div>
                    </div>
                  ) : null}

                  {editDraft.kind === "assert" ? (
                    <div className="flex flex-col gap-1">
                      <Label className="text-[10.5px] text-fg-4">预期条件</Label>
                      <Input
                        data-testid="gen-step-edit-assertion"
                        value={String(editDraft.assertion?.expected ?? "")}
                        placeholder="页面标题或元素可见"
                        onChange={(e) =>
                          setEditDraft({
                            ...editDraft,
                            assertion: { ...(editDraft.assertion ?? {}), expected: e.target.value },
                          })
                        }
                        className="h-7 text-[11.5px]"
                      />
                    </div>
                  ) : null}

                  <div className="flex items-center justify-end gap-1.5 pt-1">
                    <Button
                      type="button"
                      size="xs"
                      variant="ghost"
                      data-testid="gen-step-edit-cancel"
                      onClick={handleCancelEdit}
                    >
                      取消
                    </Button>
                    <Button
                      type="button"
                      size="xs"
                      variant="outline"
                      data-testid="gen-step-edit-save"
                      onClick={() => handleSaveEdit(idx)}
                    >
                      保存步骤
                    </Button>
                  </div>
                </div>
              ) : (
                <div
                  key={`rec-step-${idx}-${evt.kind}-${evt.timestamp ?? idx}`}
                  data-testid={`gen-recorder-step-${idx}`}
                  className="group flex items-center justify-between gap-2 rounded bg-bg-1 px-2 py-1.5 border border-edge-subtle text-fg-2 hover:border-fg-4/30 transition-colors min-w-0"
                >
                  <div className="flex items-center gap-2 min-w-0 flex-1 overflow-hidden">
                    <span className="text-[10px] text-fg-4 w-4 shrink-0 text-right">{idx + 1}</span>
                    {evt.kind === "navigate" ? (
                      <>
                        <Compass className="h-3.5 w-3.5 shrink-0 text-cyan-400" />
                        <span className="text-cyan-400 font-semibold text-[10px] shrink-0">导航</span>
                        <span className="truncate text-fg-3 text-[11px] min-w-0" title={evt.url ?? ""}>
                          {evt.url}
                        </span>
                      </>
                    ) : evt.kind === "click" ? (
                      <>
                        <MousePointerClick className="h-3.5 w-3.5 shrink-0 text-emerald-400" />
                        <span className="text-emerald-400 font-semibold text-[10px] shrink-0">点击</span>
                        <span className="truncate text-fg-3 text-[11px] min-w-0" title={evt.selector ?? ""}>
                          {evt.selector}
                        </span>
                      </>
                    ) : evt.kind === "type" ? (
                      <>
                        <Keyboard className="h-3.5 w-3.5 shrink-0 text-amber-400" />
                        <span className="text-amber-400 font-semibold text-[10px] shrink-0">输入</span>
                        <span className="truncate text-fg-3 text-[11px] min-w-0" title={`${evt.selector ?? ""} = ${evt.masked ? "••••••" : evt.text ?? ""}`}>
                          {evt.selector} = {evt.masked ? "••••••" : evt.text}
                        </span>
                      </>
                    ) : evt.kind === "select" ? (
                      <>
                        <ListFilter className="h-3.5 w-3.5 shrink-0 text-sky-400" />
                        <span className="text-sky-400 font-semibold text-[10px] shrink-0">下拉</span>
                        <span className="truncate text-fg-3 text-[11px] min-w-0" title={`${evt.selector ?? ""} → ${String(evt.assertion?.label ?? evt.text ?? "")}`}>
                          {evt.selector} → {String(evt.assertion?.label ?? evt.text ?? "")}
                        </span>
                      </>
                    ) : evt.kind === "upload" ? (
                      <>
                        <Upload className="h-3.5 w-3.5 shrink-0 text-pink-400" />
                        <span className="text-pink-400 font-semibold text-[10px] shrink-0">上传</span>
                        <span className="truncate text-fg-3 text-[11px] min-w-0" title={`${evt.selector ?? ""} ← ${evt.text || String((evt as { data?: { file_name?: string } }).data?.file_name ?? "file")}`}>
                          {evt.selector} ← {evt.text || String((evt as { data?: { file_name?: string } }).data?.file_name ?? "file")}
                        </span>
                      </>
                    ) : evt.kind === "solve_captcha" ? (
                      <>
                        <ScanText className="h-3.5 w-3.5 shrink-0 text-purple-400" />
                        <span className="text-purple-400 font-semibold text-[10px] shrink-0">验证码</span>
                        <span
                          className="truncate text-fg-3 text-[11px] min-w-0"
                          title={`${evt.selector ?? "captcha"} → ${(evt.data as { input_selector?: string })?.input_selector ?? "input"}`}
                        >
                          {evt.selector ?? "captcha"} → {(evt.data as { input_selector?: string })?.input_selector ?? "input"}
                        </span>
                      </>
                    ) : (
                      <>
                        <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-purple-400" />
                        <span className="text-purple-400 font-semibold text-[10px] shrink-0">
                          {evt.kind === "assert" ? "断言" : evt.kind.toUpperCase()}
                        </span>
                        <span className="truncate text-fg-3 text-[11px] min-w-0" title={String(evt.assertion?.description ?? evt.assertion?.expected ?? evt.selector ?? "")}>
                          {String(evt.assertion?.description ?? evt.assertion?.expected ?? evt.selector ?? "")}
                        </span>
                      </>
                    )}
                  </div>
                  <div className="flex items-center gap-0.5 shrink-0 opacity-80 group-hover:opacity-100">
                    <button
                      type="button"
                      disabled={idx === 0}
                      onClick={() => handleMoveStep(idx, "up")}
                      className="p-1 text-fg-4 hover:text-fg-1 disabled:opacity-20 disabled:pointer-events-none rounded hover:bg-bg-elev-2"
                      title="上移步骤"
                      aria-label="上移步骤"
                    >
                      <ArrowUp className="h-3 w-3" />
                    </button>
                    <button
                      type="button"
                      disabled={idx === events.length - 1}
                      onClick={() => handleMoveStep(idx, "down")}
                      className="p-1 text-fg-4 hover:text-fg-1 disabled:opacity-20 disabled:pointer-events-none rounded hover:bg-bg-elev-2"
                      title="下移步骤"
                      aria-label="下移步骤"
                    >
                      <ArrowDown className="h-3 w-3" />
                    </button>
                    <button
                      type="button"
                      data-testid={`gen-recorder-step-edit-btn-${idx}`}
                      onClick={() => handleStartEdit(idx)}
                      className="p-1 text-fg-4 hover:text-accent rounded hover:bg-bg-elev-2"
                      title="编辑步骤"
                      aria-label="编辑步骤"
                    >
                      <Pencil className="h-3 w-3" />
                    </button>
                    <button
                      type="button"
                      data-testid={`gen-recorder-step-delete-btn-${idx}`}
                      onClick={() => handleDeleteStep(idx)}
                      className="p-1 text-fg-4 hover:text-red rounded hover:bg-bg-elev-2"
                      title="删除步骤"
                      aria-label="删除步骤"
                    >
                      <Trash2 className="h-3 w-3" />
                    </button>
                  </div>
                </div>
              ),
            )}
          </div>
        )}
      </div>

      <div className="flex items-center justify-between pt-1">
        <Button
          type="button"
          size="sm"
          data-testid="gen-recorder-finalize"
          disabled={status === "running" || caseName.trim().length === 0}
          onClick={() => onFinalize(events)}
          className="self-start"
        >
          {status === "running" ? "定稿中…" : "定稿 → 创建用例"}
        </Button>
      </div>

      {status === "error" ? (
        <div data-testid="gen-error" className="rounded-md border border-red/40 bg-red/10 px-3 py-2 text-[12px] text-red">
          {errorMsg ?? "无法完成录制定稿。"}
        </div>
      ) : null}
    </div>
  );
}
