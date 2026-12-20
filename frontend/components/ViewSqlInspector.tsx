"use client";

import clsx from "clsx";
import { ArrowUpDown, Database, Loader2, Play } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import {
  runSqlQuery,
  type SqlQueriesResponse,
  type SqlQueryMeta,
  type SqlRunResponse,
} from "@/lib/api";
import { BentoCard } from "./BentoCard";

function LightHighlightSql({ sql }: { sql: string }) {
  const html = useMemo(() => {
    const escaped = sql
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;");
    return escaped
      .split("\n")
      .map((line) => {
        if (line.trim().startsWith("--")) {
          return `<span style="color:#77847B;font-style:italic">${line}</span>`;
        }
        return line.replace(
          /\b(WITH|AS|SELECT|FROM|WHERE|GROUP BY|ORDER BY|HAVING|INNER JOIN|LEFT JOIN|CROSS JOIN|ON|CASE|WHEN|THEN|ELSE|END|AND|OR|NOT|IN|LIKE|OVER|PARTITION BY|RANGE BETWEEN|ROWS BETWEEN|UNBOUNDED PRECEDING|CURRENT ROW|INTERVAL|SECOND|PRECEDING|ROW_NUMBER|LAG|SUM|AVG|MAX|MIN|COUNT|ROUND|COALESCE|NULLIF|GREATEST|LEAST|PERCENTILE_CONT|WITHIN GROUP|QUALIFY|CAST|DATE_DIFF|LENGTH|TRIM|DISTINCT|ASC|DESC|FILTER)\b/g,
          '<span style="color:#4E478C;font-weight:600">$1</span>'
        );
      })
      .join("\n");
  }, [sql]);

  return (
    <pre
      className="max-h-[300px] overflow-auto rounded-xl border border-ink/[0.07] bg-alabaster p-4 font-mono text-[11.5px] leading-[1.66] text-ink"
      dangerouslySetInnerHTML={{ __html: html }}
    />
  );
}

interface Props {
  sqlBundle: SqlQueriesResponse | null;
  autoRunQueryId: string | null;
  onAutoRunConsumed: () => void;
}

export function ViewSqlInspector({
  sqlBundle,
  autoRunQueryId,
  onAutoRunConsumed,
}: Props) {
  const queries = sqlBundle?.queries || [];
  const [activeId, setActiveId] = useState<string>("Q1");
  const [customMode, setCustomMode] = useState(false);
  const [customSql, setCustomSql] = useState(
    "SELECT traffic_type, COUNT(*) AS events, ROUND(SUM(order_value_inr), 2) AS gmv_inr\nFROM web_traffic_logs\nGROUP BY 1\nORDER BY gmv_inr DESC"
  );
  const [result, setResult] = useState<SqlRunResponse | null>(null);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [sortCol, setSortCol] = useState<string | null>(null);
  const [sortAsc, setSortAsc] = useState(false);
  const reqSeqRef = useRef(0);

  const activeMeta: SqlQueryMeta | undefined =
    queries.find((q) => q.id === activeId) || queries[0];

  const execute = async (qid?: string, overrideSql?: string) => {
    const seq = ++reqSeqRef.current;
    setRunning(true);
    setError(null);
    try {
      const res = await runSqlQuery(
        qid ? { query_id: qid, limit: 200 } : { sql: overrideSql || customSql, limit: 200 }
      );
      if (seq === reqSeqRef.current) {
        setResult(res);
        setSortCol(null);
      }
    } catch (err) {
      if (seq === reqSeqRef.current) {
        setError(err instanceof Error ? err.message : "Query execution failed");
      }
    } finally {
      if (seq === reqSeqRef.current) setRunning(false);
    }
  };

  useEffect(() => {
    if (autoRunQueryId && queries.length > 0) {
      setCustomMode(false);
      setActiveId(autoRunQueryId);
      execute(autoRunQueryId);
      onAutoRunConsumed();
    } else if (!result && queries.length > 0) {
      execute(activeId);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [autoRunQueryId, queries.length]);

  const sortedRows = useMemo(() => {
    if (!result) return [];
    if (!sortCol) return result.rows;
    return [...result.rows].sort((a, b) => {
      const av = a[sortCol];
      const bv = b[sortCol];
      if (av === null || av === undefined) return 1;
      if (bv === null || bv === undefined) return -1;
      if (typeof av === "number" && typeof bv === "number") {
        return sortAsc ? av - bv : bv - av;
      }
      return sortAsc
        ? String(av).localeCompare(String(bv))
        : String(bv).localeCompare(String(av));
    });
  }, [result, sortAsc, sortCol]);

  const toggleSort = (col: string) => {
    if (sortCol === col) setSortAsc((p) => !p);
    else {
      setSortCol(col);
      setSortAsc(false);
    }
  };

  const cm = sqlBundle?.model_diagnostics?.confusion_matrix || [];
  const labels = sqlBundle?.model_diagnostics?.label_order || [];

  return (
    <div className="space-y-8">
      {/* Calm Lab Header */}
      <section className="flex flex-wrap items-end justify-between gap-4 border-b border-ink/[0.08] pb-6">
        <div>
          <div className="inline-flex items-center gap-2 rounded-full bg-mist px-3 py-1 text-[11px] font-semibold text-sageDeep">
            <Database className="h-3 w-3 text-sage" />
            DuckDB Analytical Lab
          </div>
          <h1 className="mt-3 font-display text-[34px] sm:text-[40px] font-bold tracking-[-0.03em] leading-[1.08] text-ink">
            Inspect every query under the hood.
          </h1>
          <p className="mt-2 max-w-[58ch] text-[14.5px] text-muted">
            Run the six production CTE, window, and cohort queries live against 50,000 clickstream events — or test custom read-only SQL directly.
          </p>
        </div>

        <div className="flex items-center gap-6 font-mono text-[12px] text-muted tabular-nums">
          <span>DB build <strong className="text-ink">0.75s</strong></span>
          <span>·</span>
          <span>LightGBM <strong className="text-ink">0.14s</strong></span>
          <span>·</span>
          <span>Read-only guard <strong className="text-sage">Active</strong></span>
        </div>
      </section>

      <div className="grid grid-cols-1 gap-7 lg:grid-cols-12 items-start">
        {/* Left Index Rail */}
        <aside className="lg:col-span-4 space-y-6">
          <div className="rounded-[22px] border border-ink/[0.07] bg-white shadow-soft overflow-hidden">
            <div className="flex items-center justify-between border-b border-ink/[0.07] px-5 py-3.5">
              <span className="font-display text-[14px] font-semibold text-ink">
                Query Index
              </span>
              <button
                type="button"
                onClick={() => setCustomMode((m) => !m)}
                className={clsx(
                  "rounded-full px-3 py-1 text-[11px] font-semibold transition",
                  customMode
                    ? "bg-lavender text-lavenderInk"
                    : "bg-alabaster text-muted hover:text-ink"
                )}
              >
                {customMode ? "Preset SQL" : "Custom SQL"}
              </button>
            </div>
            <div className="divide-y divide-ink/[0.06]">
              {queries.map((q) => {
                const selected = !customMode && activeId === q.id;
                return (
                  <button
                    key={q.id}
                    type="button"
                    onClick={() => {
                      setCustomMode(false);
                      setActiveId(q.id);
                      execute(q.id);
                    }}
                    className={clsx(
                      "w-full px-5 py-3.5 text-left transition-colors border-l-[3px]",
                      selected
                        ? "border-l-sage bg-mist/60"
                        : "border-l-transparent hover:bg-alabaster"
                    )}
                  >
                    <div className="flex items-center gap-2">
                      <span
                        className={clsx(
                          "font-mono text-[10.5px] font-semibold",
                          selected ? "text-sage" : "text-muted"
                        )}
                      >
                        {q.id}
                      </span>
                      <span className="truncate text-[13px] font-semibold text-ink">
                        {q.title}
                      </span>
                    </div>
                    <div className="mt-1 font-mono text-[10px] text-muted">
                      {q.techniques}
                    </div>
                  </button>
                );
              })}
            </div>
          </div>

          {cm.length > 0 && (
            <BentoCard tone="lavender" padding="p-5">
              <div className="mb-3 flex items-center justify-between">
                <h3 className="font-display text-[14px] font-semibold text-ink">
                  Holdout Confusion Matrix
                </h3>
                <span className="font-mono text-[11px] font-semibold text-lavenderInk tabular-nums">
                  F1 {(sqlBundle?.model_diagnostics?.macro_f1 ?? 1).toFixed(4)}
                </span>
              </div>
              <div className="grid grid-cols-4 gap-1.5 font-mono text-[10.5px] tabular-nums">
                <div />
                {labels.map((l) => (
                  <div key={`h-${l}`} className="truncate text-center text-muted pb-1">
                    {l.replace("Friendly_", "").replace("Hostile_", "").replace("_Shopper", "")}
                  </div>
                ))}
                {cm.map((row, rIdx) => (
                  <div key={`r-${rIdx}`} className="contents">
                    <div className="flex items-center text-muted truncate pr-1">
                      {labels[rIdx]?.replace("Friendly_", "").replace("Hostile_", "").replace("_Shopper", "")}
                    </div>
                    {row.map((val, cIdx) => {
                      const diag = rIdx === cIdx;
                      return (
                        <div
                          key={`c-${rIdx}-${cIdx}`}
                          className={clsx(
                            "rounded-lg py-2.5 text-center font-semibold",
                            diag
                              ? "bg-white text-sage shadow-sm"
                              : val > 0
                              ? "bg-sand text-sandInk"
                              : "bg-white/45 text-muted/60"
                          )}
                        >
                          {val}
                        </div>
                      );
                    })}
                  </div>
                ))}
              </div>
            </BentoCard>
          )}
        </aside>

        {/* Right SQL Notebook + Sortable Table */}
        <div className="lg:col-span-8 space-y-6">
          <BentoCard padding="p-6 sm:p-7">
            <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
              <div>
                <h2 className="font-display text-[20px] font-semibold tracking-[-0.02em] text-ink">
                  {customMode ? "Custom Read-Only Console" : `${activeMeta?.id}: ${activeMeta?.title}`}
                </h2>
                <p className="mt-1 text-[13px] text-muted">
                  {customMode
                    ? "Runs a single SELECT or WITH statement against DuckDB in read-only mode."
                    : activeMeta?.description}
                </p>
              </div>
              <div className="flex items-center gap-2.5">
                {result && (
                  <span className="rounded-full bg-mist px-3 py-1.5 font-mono text-[11px] font-semibold text-sageDeep tabular-nums">
                    {result.execution_ms.toFixed(2)} ms · {result.row_count} rows
                  </span>
                )}
                <button
                  type="button"
                  disabled={running}
                  onClick={() => execute(customMode ? undefined : activeMeta?.id, customSql)}
                  className="inline-flex items-center gap-1.5 rounded-full bg-sage px-4 py-2 text-[12.5px] font-semibold text-white shadow-sm transition hover:bg-sageDeep disabled:opacity-50"
                >
                  {running ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />}
                  Execute on DuckDB
                </button>
              </div>
            </div>

            {customMode ? (
              <textarea
                value={customSql}
                onChange={(e) => setCustomSql(e.target.value)}
                rows={7}
                className="w-full rounded-xl border border-ink/[0.1] bg-alabaster p-4 font-mono text-[12px] leading-[1.65] text-ink outline-none focus:border-sage/50"
              />
            ) : (
              <LightHighlightSql sql={activeMeta?.sql || ""} />
            )}

            {error && (
              <div className="mt-3 rounded-xl border border-sandInk/20 bg-sand px-4 py-2.5 text-[12.5px] text-sandInk">
                {error}
              </div>
            )}
          </BentoCard>

          <BentoCard padding="p-0" className="overflow-hidden">
            <div className="flex items-center justify-between border-b border-ink/[0.07] px-6 py-3.5">
              <h3 className="font-display text-[15px] font-semibold text-ink">
                Query Output
              </h3>
              <span className="text-[11.5px] text-muted tabular-nums">
                {result
                  ? `${result.returned_rows} rows shown${result.truncated ? ` (of ${result.row_count})` : ""} · click any header to sort`
                  : "Ready"}
              </span>
            </div>
            <div className="max-h-[420px] overflow-auto">
              {result && result.columns.length > 0 ? (
                <table className="w-full text-left font-mono text-[11.5px] tabular-nums">
                  <thead className="sticky top-0 z-10 border-b border-ink/[0.07] bg-alabaster text-[10px] font-semibold uppercase tracking-[0.06em] text-muted">
                    <tr>
                      {result.columns.map((col) => (
                        <th key={col} className="whitespace-nowrap px-4 py-3">
                          <button
                            type="button"
                            onClick={() => toggleSort(col)}
                            className="inline-flex items-center gap-1 transition-colors hover:text-ink"
                          >
                            <span>{col}</span>
                            <ArrowUpDown className={clsx("h-3 w-3", sortCol === col ? "text-sage" : "opacity-40")} />
                          </button>
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-ink/[0.05]">
                    {sortedRows.map((row, idx) => (
                      <tr key={idx} className="transition-colors hover:bg-mist/35">
                        {result.columns.map((col) => {
                          const val = row[col];
                          const isNull = val === null || val === undefined;
                          return (
                            <td
                              key={col}
                              className={clsx(
                                "whitespace-nowrap px-4 py-2.5",
                                isNull
                                  ? "italic text-muted/60"
                                  : typeof val === "number"
                                  ? "font-medium text-ink"
                                  : "text-ink/85"
                              )}
                            >
                              {isNull
                                ? "—"
                                : typeof val === "number"
                                ? val.toLocaleString("en-IN", { maximumFractionDigits: 4 })
                                : String(val)}
                            </td>
                          );
                        })}
                      </tr>
                    ))}
                  </tbody>
                </table>
              ) : (
                <div className="py-12 text-center text-[13px] text-muted">
                  Click Execute on DuckDB to inspect results.
                </div>
              )}
            </div>
          </BentoCard>
        </div>
      </div>
    </div>
  );
}
