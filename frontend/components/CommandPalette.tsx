"use client";

import { AnimatePresence, motion } from "framer-motion";
import {
  ArrowRight,
  Compass,
  Database,
  RefreshCw,
  Search,
  Sparkles,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import type { CatalogSku } from "@/lib/api";
import type { ViewId } from "./TopCommandHeader";

interface PaletteAction {
  id: string;
  group: string;
  label: string;
  hint: string;
  icon: "view" | "sku" | "sql" | "action";
  onRun: () => void;
}

interface CommandPaletteProps {
  open: boolean;
  onClose: () => void;
  onNavigate: (view: ViewId) => void;
  onSelectSku: (skuId: string) => void;
  onRunSql: (queryId: string) => void;
  onRefreshMetrics: () => void;
  skus: CatalogSku[];
}

export function CommandPalette({
  open,
  onClose,
  onNavigate,
  onSelectSku,
  onRunSql,
  onRefreshMetrics,
  skus,
}: CommandPaletteProps) {
  const [query, setQuery] = useState("");
  const [activeIdx, setActiveIdx] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (open) {
      setQuery("");
      setActiveIdx(0);
      setTimeout(() => inputRef.current?.focus(), 20);
    }
  }, [open]);

  const actions = useMemo<PaletteAction[]>(() => {
    const base: PaletteAction[] = [
      {
        id: "nav-01",
        group: "Views",
        label: "Overview — Edge Telemetry & Firewall",
        hint: "Traffic topology, live stream & classifier lab",
        icon: "view",
        onRun: () => onNavigate("telemetry"),
      },
      {
        id: "nav-02",
        group: "Views",
        label: "Shelf Studio — AI Discoverability Optimizer",
        hint: "Audit SKUs, rewrite copy & export JSON-LD",
        icon: "view",
        onRun: () => onNavigate("studio"),
      },
      {
        id: "nav-03",
        group: "Views",
        label: "ROI Simulator — Financial Impact Model",
        hint: "Value bridge & 12-month GMV forecast",
        icon: "view",
        onRun: () => onNavigate("cfo"),
      },
      {
        id: "nav-04",
        group: "Views",
        label: "SQL Lab — DuckDB Query Inspector",
        hint: "Run live CTE & window benchmarks",
        icon: "view",
        onRun: () => onNavigate("sql"),
      },
      {
        id: "act-refresh",
        group: "Actions",
        label: "Refresh Live DuckDB Metrics",
        hint: "Bypass API cache and recompute",
        icon: "action",
        onRun: onRefreshMetrics,
      },
      ...["Q1", "Q2", "Q3", "Q4", "Q5", "Q6"].map((qid) => ({
        id: `sql-${qid}`,
        group: "DuckDB Queries",
        label: `Run ${qid} in SQL Lab`,
        hint: "Execute live benchmark",
        icon: "sql" as const,
        onRun: () => onRunSql(qid),
      })),
    ];

    const worstSkus = skus.slice(0, 10).map((s) => ({
      id: `sku-${s.sku_id}`,
      group: "Priority Gap SKUs",
      label: `${s.sku_id} · ${s.title}`,
      hint: `${s.ai_score.toFixed(1)}/100 · ${s.category}`,
      icon: "sku" as const,
      onRun: () => onSelectSku(s.sku_id),
    }));

    return [...base, ...worstSkus];
  }, [onNavigate, onRefreshMetrics, onRunSql, onSelectSku, skus]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return actions.slice(0, 12);
    return actions
      .filter(
        (a) =>
          a.label.toLowerCase().includes(q) ||
          a.hint.toLowerCase().includes(q) ||
          a.group.toLowerCase().includes(q)
      )
      .slice(0, 12);
  }, [actions, query]);

  useEffect(() => {
    setActiveIdx(0);
  }, [query]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
      else if (e.key === "ArrowDown") {
        e.preventDefault();
        setActiveIdx((i) => Math.min(i + 1, Math.max(0, filtered.length - 1)));
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        setActiveIdx((i) => Math.max(i - 1, 0));
      } else if (e.key === "Enter" && filtered[activeIdx]) {
        e.preventDefault();
        filtered[activeIdx].onRun();
        onClose();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [activeIdx, filtered, onClose, open]);

  const renderIcon = (kind: PaletteAction["icon"]) => {
    if (kind === "sku") return <Sparkles className="h-4 w-4 text-lavenderInk" />;
    if (kind === "sql") return <Database className="h-4 w-4 text-sage" />;
    if (kind === "action") return <RefreshCw className="h-4 w-4 text-sandInk" />;
    return <Compass className="h-4 w-4 text-ink/70" />;
  };

  return (
    <AnimatePresence>
      {open && (
        <motion.div
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.16 }}
          onClick={onClose}
          className="fixed inset-0 z-50 flex items-start justify-center bg-ink/25 px-4 pt-[12vh] backdrop-blur-sm"
        >
          <motion.div
            initial={{ opacity: 0, scale: 0.97, y: -8 }}
            animate={{ opacity: 1, scale: 1, y: 0 }}
            exit={{ opacity: 0, scale: 0.98, y: -6 }}
            transition={{ duration: 0.18, ease: [0.22, 1, 0.36, 1] }}
            onClick={(e) => e.stopPropagation()}
            className="w-full max-w-xl overflow-hidden rounded-[22px] border border-ink/10 bg-white/95 shadow-modal backdrop-blur-xl"
          >
            <div className="flex items-center gap-3 border-b border-ink/[0.07] px-5 py-4">
              <Search className="h-4 w-4 text-sage" />
              <input
                ref={inputRef}
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Jump to a view, SKU (SKU-0299), or SQL query…"
                className="w-full bg-transparent text-[14px] text-ink placeholder-muted outline-none"
              />
              <kbd className="rounded-md border border-ink/[0.08] bg-alabaster px-2 py-0.5 font-mono text-[10px] text-muted">
                ESC
              </kbd>
            </div>

            <div className="max-h-[380px] overflow-y-auto p-2.5">
              {filtered.length === 0 ? (
                <div className="px-4 py-10 text-center text-[13px] text-muted">
                  No matching views, SKUs, or queries found.
                </div>
              ) : (
                filtered.map((item, idx) => (
                  <button
                    key={item.id}
                    type="button"
                    onMouseEnter={() => setActiveIdx(idx)}
                    onClick={() => {
                      item.onRun();
                      onClose();
                    }}
                    className={`flex w-full items-center justify-between rounded-xl px-3.5 py-2.5 text-left transition-colors ${
                      idx === activeIdx
                        ? "bg-mist text-ink"
                        : "text-ink/80 hover:bg-alabaster"
                    }`}
                  >
                    <div className="flex items-center gap-3 min-w-0">
                      <span
                        className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-ink/[0.06] ${
                          item.icon === "sku"
                            ? "bg-lavender/60"
                            : item.icon === "action"
                            ? "bg-sand/80"
                            : "bg-white"
                        }`}
                      >
                        {renderIcon(item.icon)}
                      </span>
                      <div className="min-w-0">
                        <div className="truncate text-[13.5px] font-medium">
                          {item.label}
                        </div>
                        <div className="truncate text-[11.5px] text-muted">
                          {item.group} · {item.hint}
                        </div>
                      </div>
                    </div>
                    <ArrowRight
                      className={`h-3.5 w-3.5 shrink-0 text-sage transition-opacity ${
                        idx === activeIdx ? "opacity-100" : "opacity-0"
                      }`}
                    />
                  </button>
                ))
              )}
            </div>

            <div className="flex items-center justify-between border-t border-ink/[0.07] bg-alabaster/70 px-5 py-2.5 text-[11px] text-muted">
              <span>Quick navigation</span>
              <span className="font-mono text-[10px]">↑↓ select · ↵ open</span>
            </div>
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
