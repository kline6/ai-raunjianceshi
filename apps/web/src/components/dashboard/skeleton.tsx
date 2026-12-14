import { Skeleton } from "@/components/ui/skeleton";

export function DashboardSkeleton() {
  return (
    <div className="grid gap-4" data-testid="dashboard-skeleton" aria-busy="true">
      <div className="dv-kpis">
        {Array.from({ length: 4 }, (_, i) => (
          <Skeleton key={i} className="h-[116px] rounded-xl" />
        ))}
      </div>
      {[242, 350].map((height) => (
        <div key={height} className="dv-columns">
          <Skeleton className="rounded-xl" style={{ height }} />
          <Skeleton className="rounded-xl" style={{ height }} />
        </div>
      ))}
      <Skeleton className="h-20 rounded-xl" />
    </div>
  );
}
