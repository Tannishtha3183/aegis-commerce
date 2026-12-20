"use client";

import { AnimatePresence, motion } from "framer-motion";
import { useCallback, useEffect, useState } from "react";
import { CommandPalette } from "@/components/CommandPalette";
import { TopCommandHeader, type ViewId } from "@/components/TopCommandHeader";
import { ViewCfoSimulator } from "@/components/ViewCfoSimulator";
import { ViewEdgeTelemetry } from "@/components/ViewEdgeTelemetry";
import { ViewShelfStudio } from "@/components/ViewShelfStudio";
import { ViewSqlInspector } from "@/components/ViewSqlInspector";
import {
  getCatalogSkus,
  getHealth,
  getSqlQueries,
  getTrafficMetrics,
  type CatalogResponse,
  type HealthData,
  type SqlQueriesResponse,
  type TrafficMetrics,
} from "@/lib/api";

export default function HomePage() {
  const [activeView, setActiveView] = useState<ViewId>("telemetry");
  const [paletteOpen, setPaletteOpen] = useState(false);

  const [health, setHealth] = useState<HealthData | null>(null);
  const [metrics, setMetrics] = useState<TrafficMetrics | null>(null);
  const [catalog, setCatalog] = useState<CatalogResponse | null>(null);
  const [sqlBundle, setSqlBundle] = useState<SqlQueriesResponse | null>(null);
  const [apiLatencyMs, setApiLatencyMs] = useState<number | null>(null);
  const [apiError, setApiError] = useState<string | null>(null);

  const [selectedSkuId, setSelectedSkuId] = useState<string | null>(null);
  const [autoRunSqlId, setAutoRunSqlId] = useState<string | null>(null);

  const loadAll = useCallback(async (refreshMetrics = false) => {
    try {
      const [h, m, c, s] = await Promise.all([
        getHealth(),
        getTrafficMetrics(refreshMetrics),
        getCatalogSkus(),
        getSqlQueries(),
      ]);
      setHealth(h);
      setMetrics(m.data);
      setApiLatencyMs(m.wireMs);
      setCatalog(c);
      setSqlBundle(s);
      setApiError(null);
    } catch (err) {
      setApiError(err instanceof Error ? err.message : "Failed to reach FastAPI backend");
    }
  }, []);

  useEffect(() => {
    loadAll(false);
    const poll = window.setInterval(async () => {
      try {
        const h = await getHealth();
        setHealth(h);
        if (h.wire_ms !== undefined) setApiLatencyMs(h.wire_ms);
        setApiError(null);
      } catch (err) {
        setApiError(err instanceof Error ? err.message : "Backend offline");
      }
    }, 10_000);
    return () => window.clearInterval(poll);
  }, [loadAll]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setPaletteOpen((prev) => !prev);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  return (
    <div className="min-h-screen flex flex-col">
      <TopCommandHeader
        activeView={activeView}
        onSelectView={setActiveView}
        onOpenPalette={() => setPaletteOpen(true)}
        health={health}
        apiLatencyMs={apiLatencyMs}
        apiError={apiError}
      />

      <main className="mx-auto w-full max-w-[1380px] flex-1 px-5 sm:px-8 py-9 sm:py-11">
        {apiError && (
          <div className="mb-7 rounded-2xl border border-sandInk/20 bg-sand px-5 py-3.5 text-[13px] text-sandInk">
            <strong>Backend offline:</strong> {apiError}. Ensure FastAPI is running on{" "}
            <code className="font-mono text-[12px]">http://127.0.0.1:8000</code>.
          </div>
        )}

        <AnimatePresence mode="wait">
          <motion.div
            key={activeView}
            initial={{ opacity: 0, y: 10 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -6 }}
            transition={{ duration: 0.22, ease: [0.22, 1, 0.36, 1] }}
          >
            {activeView === "telemetry" && (
              <ViewEdgeTelemetry
                metrics={metrics}
                diagnostics={sqlBundle?.model_diagnostics ?? null}
                onJumpStudio={() => setActiveView("studio")}
              />
            )}
            {activeView === "studio" && (
              <ViewShelfStudio
                skus={catalog?.skus ?? []}
                selectedSkuId={selectedSkuId}
                onSelectSkuId={setSelectedSkuId}
              />
            )}
            {activeView === "cfo" && (
              <ViewCfoSimulator
                baseline={catalog?.roi_baseline ?? null}
                metrics={metrics}
                skus={catalog?.skus ?? []}
                diagnostics={sqlBundle?.model_diagnostics ?? null}
              />
            )}
            {activeView === "sql" && (
              <ViewSqlInspector
                sqlBundle={sqlBundle}
                autoRunQueryId={autoRunSqlId}
                onAutoRunConsumed={() => setAutoRunSqlId(null)}
              />
            )}
          </motion.div>
        </AnimatePresence>
      </main>

      <footer className="mt-8 border-t border-ink/[0.07] bg-alabaster/70 py-6">
        <div className="mx-auto flex max-w-[1380px] flex-wrap items-center justify-between gap-3 px-5 sm:px-8 text-[12px] text-muted">
          <div className="flex items-center gap-2">
            <span className="h-2 w-2 rounded-full bg-sage" />
            <span className="font-medium text-ink">Aegis Commerce</span>
            <span>· DuckDB, LightGBM, FastAPI &amp; Gemini 2.5 Flash</span>
          </div>
          <div>
            Press{" "}
            <kbd className="rounded border border-ink/[0.1] bg-white px-1.5 py-0.5 font-mono text-[10px] text-ink">
              ⌘K
            </kbd>{" "}
            for quick search
          </div>
        </div>
      </footer>

      <CommandPalette
        open={paletteOpen}
        onClose={() => setPaletteOpen(false)}
        onNavigate={setActiveView}
        onSelectSku={(skuId) => {
          setSelectedSkuId(skuId);
          setActiveView("studio");
        }}
        onRunSql={(qid) => {
          setAutoRunSqlId(qid);
          setActiveView("sql");
        }}
        onRefreshMetrics={() => loadAll(true)}
        skus={catalog?.skus ?? []}
      />
    </div>
  );
}
