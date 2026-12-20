"use client";

import clsx from "clsx";
import { motion } from "framer-motion";
import { Search } from "lucide-react";
import type { HealthData } from "@/lib/api";

export type ViewId = "telemetry" | "studio" | "cfo" | "sql";

const VIEWS: Array<{ id: ViewId; num: string; label: string }> = [
  { id: "telemetry", num: "01", label: "Overview" },
  { id: "studio", num: "02", label: "Shelf Studio" },
  { id: "cfo", num: "03", label: "ROI Simulator" },
  { id: "sql", num: "04", label: "SQL Lab" },
];

interface TopCommandHeaderProps {
  activeView: ViewId;
  onSelectView: (v: ViewId) => void;
  onOpenPalette: () => void;
  health: HealthData | null;
  apiLatencyMs: number | null;
  apiError: string | null;
  isWaking?: boolean;
}

export function TopCommandHeader({
  activeView,
  onSelectView,
  onOpenPalette,
  health,
  apiLatencyMs,
  apiError,
  isWaking = false,
}: TopCommandHeaderProps) {
  const isHealthy = health?.status === "healthy" && !apiError;
  const statusLabel = isHealthy ? "Live" : isWaking ? "Waking" : "Offline";
  const shownLatency =
    apiLatencyMs !== null
      ? `${apiLatencyMs.toFixed(1)} ms`
      : health?.wire_ms !== undefined
      ? `${health.wire_ms.toFixed(1)} ms`
      : "—";

  return (
    <header className="sticky top-0 z-30 border-b border-ink/[0.07] bg-alabaster/85 backdrop-blur-xl">
      <div className="mx-auto flex max-w-[1380px] items-center justify-between gap-4 px-5 sm:px-8 h-[68px]">
        {/* Brand mark — geometric botanical wave */}
        <button
          type="button"
          onClick={() => onSelectView("telemetry")}
          className="group flex items-center gap-3 text-left focus:outline-none"
        >
          <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-mist border border-sage/20 transition-transform duration-200 group-hover:scale-105">
            <svg viewBox="0 0 24 24" className="h-[19px] w-[19px]" fill="none" aria-hidden="true">
              <path
                d="M12 3C7.8 3 4.5 6.4 4.5 11.2c0 3.7 2.1 6.7 5.2 8.2"
                stroke="#477D69"
                strokeWidth="1.9"
                strokeLinecap="round"
              />
              <path
                d="M12 21c4.2 0 7.5-3.4 7.5-8.2 0-3.7-2.1-6.7-5.2-8.2"
                stroke="#273B33"
                strokeWidth="1.9"
                strokeLinecap="round"
                strokeOpacity="0.65"
              />
              <circle cx="12" cy="12" r="2.2" fill="#477D69" />
            </svg>
          </span>
          <div className="hidden sm:block leading-tight">
            <div className="font-display text-[15.5px] font-bold tracking-[-0.025em] text-ink">
              Aegis
            </div>
            <div className="text-[11px] font-medium text-muted">
              Commerce Intelligence
            </div>
          </div>
        </button>

        {/* Center Underline Navigation */}
        <nav
          aria-label="Primary Navigation"
          className="flex items-center gap-1 sm:gap-2 overflow-x-auto h-full"
        >
          {VIEWS.map((view) => {
            const active = activeView === view.id;
            return (
              <button
                key={view.id}
                type="button"
                onClick={() => onSelectView(view.id)}
                className={clsx(
                  "relative flex h-full items-center whitespace-nowrap px-2.5 sm:px-4 text-[13.5px] transition-colors",
                  active
                    ? "font-semibold text-ink"
                    : "font-medium text-muted hover:text-ink"
                )}
              >
                <span className="flex items-center gap-1.5">
                  <span
                    className={clsx(
                      "hidden md:inline font-mono text-[10px] tracking-wider",
                      active ? "text-sage" : "text-muted/60"
                    )}
                  >
                    {view.num}
                  </span>
                  <span>{view.label}</span>
                </span>
                {active && (
                  <motion.span
                    layoutId="editorialNavIndicator"
                    transition={{ type: "spring", stiffness: 420, damping: 34 }}
                    className="absolute inset-x-2 bottom-0 h-[2px] rounded-full bg-sage"
                  />
                )}
              </button>
            );
          })}
        </nav>

        {/* Right: Calm Live Status + Quick Search Trigger */}
        <div className="flex items-center gap-2.5">
          <div
            className={clsx(
              "hidden lg:flex items-center gap-2 rounded-full border px-3 py-1.5 font-mono text-[11px] tabular-nums transition-colors",
              isHealthy
                ? "border-sage/20 bg-white/80 text-ink"
                : isWaking
                ? "border-sage/25 bg-mist/70 text-ink"
                : "border-sandInk/25 bg-sand text-sandInk"
            )}
            title="Live FastAPI + DuckDB round-trip latency"
          >
            <span className="relative flex h-2 w-2">
              {(isHealthy || isWaking) && (
                <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-sage opacity-45" />
              )}
              <span
                className={clsx(
                  "relative inline-flex h-2 w-2 rounded-full",
                  isHealthy || isWaking ? "bg-sage" : "bg-sandInk"
                )}
              />
            </span>
            <span className="text-muted">{statusLabel}</span>
            <span className="font-semibold text-ink">{shownLatency}</span>
          </div>

          <button
            type="button"
            onClick={onOpenPalette}
            className="flex items-center gap-2 rounded-full border border-ink/[0.10] bg-white px-3.5 py-1.5 text-[12.5px] font-medium text-muted shadow-sm transition hover:border-sage/40 hover:text-ink"
            aria-label="Open quick search"
          >
            <Search className="h-3.5 w-3.5 text-sage" strokeWidth={2} />
            <span className="hidden sm:inline">Search</span>
            <kbd className="hidden sm:inline rounded-md bg-alabaster px-1.5 py-0.5 font-mono text-[10px] text-muted border border-ink/[0.06]">
              ⌘K
            </kbd>
          </button>
        </div>
      </div>
    </header>
  );
}
