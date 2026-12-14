import { createFileRoute } from "@tanstack/react-router";
import { formatRelativeTime } from "@/lib/date";
import {
  AlertTriangle,
  BookText,
  FileJson,
  Globe,
  type LucideIcon,
  Notebook,
  Plus,
} from "lucide-react";
import { Suspense } from "react";
import { useTranslation } from "react-i18next";

import { DocsSkeleton } from "@/components/docs/skeleton";
import { DisabledTooltip } from "@/components/shared/DisabledTooltip";
import { EmptyState } from "@/components/shared/EmptyState";
import { ErrorBoundary } from "@/components/shared/ErrorBoundary";
import { Button } from "@/components/ui/button";
import { useDocuments } from "@/hooks/use-documents";
import type { components } from "@/lib/api-types";
import { useCapabilities } from "@/stores/use-capabilities";

type Doc = components["schemas"]["DocumentListItem"];

const READ_ONLY_REASON = "此页面仅支持查看已索引的文档，暂不支持添加或同步来源。";

const KIND_ICON: Record<Doc["kind"], LucideIcon> = {
  PRD: BookText,
  OPENAPI: FileJson,
  URL_CRAWL: Globe,
  LINEAR_ISSUE: Notebook,
  NOTION_PAGE: Notebook,
  CUSTOM: BookText,
};

const KIND_LABEL: Record<Doc["kind"], string> = {
  PRD: "PRD",
  OPENAPI: "OpenAPI",
  URL_CRAWL: "URL 抓取",
  LINEAR_ISSUE: "Linear",
  NOTION_PAGE: "Notion",
  CUSTOM: "自定义",
};

/**
 * 按能力层级选择索引标签（UI_SPEC § 3.11）：
 *   - `embeddings_semantic` →「语义」
 *   - 否则若后端报告 `fastembed` →「语义（fastembed）」
 *   - 否则 →「FTS」
 */
function useIndexingLabel(): string {
  return useCapabilities((s) => {
    const caps = s.capabilities;
    if (!caps) return "FTS";
    if (caps.features.semantic_search) {
      if (caps.embeddings.backend === "fastembed") return "语义（fastembed）";
      return "语义";
    }
    return "FTS";
  });
}

function DocCard({ doc }: { doc: Doc }): React.ReactElement {
  const indexing = useIndexingLabel();
  const Icon = KIND_ICON[doc.kind];
  const indexedRel =
    doc.indexed_at !== null && doc.indexed_at !== undefined
      ? formatRelativeTime(doc.indexed_at)
      : "从未";

  return (
    <article
      data-testid="doc-card"
      data-doc-id={doc.id}
      className="flex min-w-0 flex-col gap-2 rounded-xl border border-border bg-bg-elev-1 p-4 sm:p-5"
    >
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-3">
          <span className="inline-flex h-8 w-8 items-center justify-center rounded-md bg-bg-elev-2 text-fg-3">
            <Icon className="h-4 w-4" aria-hidden="true" />
          </span>
          <div className="flex flex-col">
            <h3 className="text-[13px] font-semibold text-fg-1">{doc.title}</h3>
            <span className="font-mono text-[10.5px] text-fg-5">{KIND_LABEL[doc.kind]}</span>
          </div>
        </div>
      </div>
      <p className="text-[12px] text-fg-3">
        <span className="font-mono text-fg-4">{doc.chunk_count}</span> 个分块 ·{" "}
        <span data-testid="doc-indexing-label">{indexing}</span> 索引于 {indexedRel}
      </p>
      <footer className="flex items-center justify-between border-t border-border pt-2 text-[11.5px] text-fg-5">
        <span className="font-mono">已生成 0 个测试用例</span>
        <DisabledTooltip reason={READ_ONLY_REASON}>
          <Button type="button" size="sm" variant="outline" disabled aria-description={READ_ONLY_REASON}>
            重新同步
          </Button>
        </DisabledTooltip>
      </footer>
    </article>
  );
}

function DocsBody(): React.ReactElement {
  const { data } = useDocuments();
  if (data.items.length === 0) {
    return (
      <EmptyState
        icon={BookText}
        title="未连接任何来源"
        subtitle={READ_ONLY_REASON}
        action={{ label: "添加来源", variant: "outline", disabledReason: READ_ONLY_REASON }}
      />
    );
  }
  return (
    <div className="grid grid-cols-1 gap-4 sm:grid-cols-2" data-testid="docs-grid">
      {data.items.map((d) => (
        <DocCard key={d.id} doc={d} />
      ))}
    </div>
  );
}

function DocsHeader(): React.ReactElement {
  const { t } = useTranslation();
  return (
    <header className="flex flex-wrap items-center justify-between gap-3" data-testid="docs-header">
      <h2 className="text-page-title font-extrabold leading-[1.14] tracking-[-.027em] text-fg-1">{t("docs.title")}</h2>
      <DisabledTooltip reason={READ_ONLY_REASON}>
        <Button type="button" size="sm" disabled aria-description={READ_ONLY_REASON}>
          <Plus className="h-3.5 w-3.5" aria-hidden="true" />
          添加来源
        </Button>
      </DisabledTooltip>
    </header>
  );
}

function DocsError({ reset }: { reset: () => void }): React.ReactElement {
  return (
    <EmptyState
      icon={AlertTriangle}
      title="文档加载失败"
      action={{ label: "重试", onClick: reset }}
    />
  );
}

function Docs(): React.ReactElement {
  return (
    <section className="flex flex-col gap-4" data-testid="docs-screen">
      <DocsHeader />
      <ErrorBoundary fallback={({ reset }) => <DocsError reset={reset} />}>
        <Suspense fallback={<DocsSkeleton />}>
          <DocsBody />
        </Suspense>
      </ErrorBoundary>
    </section>
  );
}

export const Route = createFileRoute("/_app/docs")({
  component: Docs,
  staticData: { title: "文档" },
});
