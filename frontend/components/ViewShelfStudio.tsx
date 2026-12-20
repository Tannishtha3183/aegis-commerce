"use client";

import clsx from "clsx";
import { motion } from "framer-motion";
import {
  Check,
  Copy,
  Download,
  Globe,
  Loader2,
  Search,
  Sparkles,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import {
  auditProduct,
  type CatalogSku,
  type ProductAuditResponse,
} from "@/lib/api";
import { formatInr, parseSpecsSafe } from "@/lib/format";
import { BentoCard } from "./BentoCard";

function ScoreRing({
  score,
  label,
  grade,
  stroke,
  track,
}: {
  score: number;
  label: string;
  grade: string;
  stroke: string;
  track: string;
}) {
  const radius = 50;
  const circ = 2 * Math.PI * radius;
  const offset = circ - (Math.max(0, Math.min(100, score)) / 100) * circ;
  return (
    <div className="flex flex-col items-center">
      <div className="relative flex h-[132px] w-[132px] items-center justify-center">
        <svg viewBox="0 0 124 124" className="h-full w-full -rotate-90">
          <circle cx="62" cy="62" r={radius} stroke={track} strokeWidth="9" fill="none" />
          <motion.circle
            cx="62"
            cy="62"
            r={radius}
            stroke={stroke}
            strokeWidth="9"
            strokeLinecap="round"
            fill="none"
            strokeDasharray={circ}
            initial={{ strokeDashoffset: circ }}
            animate={{ strokeDashoffset: offset }}
            transition={{ duration: 0.72, ease: [0.22, 1, 0.36, 1] }}
          />
        </svg>
        <div className="absolute inset-0 flex flex-col items-center justify-center font-mono tabular-nums">
          <span className="text-[25px] font-bold text-ink leading-none">
            {score.toFixed(1)}
          </span>
          <span className="mt-1 text-[10px] font-semibold tracking-wider text-muted">
            GRADE {grade}
          </span>
        </div>
      </div>
      <span className="mt-1.5 text-[11.5px] font-semibold text-muted">{label}</span>
    </div>
  );
}

function LightHighlightedJson({ code }: { code: string }) {
  const highlighted = useMemo(() => {
    const escaped = code
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;");
    return escaped.replace(
      /("(?:\\u[a-fA-F0-9]{4}|\\[^u]|[^\\"])*"(\s*:)?|\b(true|false|null)\b|-?\d+(?:\.\d*)?)/g,
      (match, _g1, isKey) => {
        if (isKey) return `<span style="color:#4E478C;font-weight:600">${match}</span>`;
        if (match.startsWith('"')) return `<span style="color:#366252">${match}</span>`;
        if (match === "true" || match === "false") return `<span style="color:#8F5438">${match}</span>`;
        return `<span style="color:#273B33;font-weight:600">${match}</span>`;
      }
    );
  }, [code]);

  return (
    <pre
      className="max-h-[340px] overflow-auto rounded-xl border border-ink/[0.07] bg-alabaster p-4 font-mono text-[11.5px] leading-[1.68] text-ink"
      dangerouslySetInnerHTML={{ __html: highlighted }}
    />
  );
}

interface Props {
  skus: CatalogSku[];
  selectedSkuId: string | null;
  onSelectSkuId: (skuId: string) => void;
}

export function ViewShelfStudio({ skus, selectedSkuId, onSelectSkuId }: Props) {
  const [search, setSearch] = useState("");
  const [catFilter, setCatFilter] = useState("All");
  const [onlyGaps, setOnlyGaps] = useState(true);
  const [urlInput, setUrlInput] = useState("");

  const [audit, setAudit] = useState<ProductAuditResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const [copyFailed, setCopyFailed] = useState(false);
  const [auditNonce, setAuditNonce] = useState(0);
  const auditSeqRef = useRef(0);

  const readyCount = useMemo(() => skus.filter((s) => s.is_ai_ready).length, [skus]);
  const meanScore = useMemo(
    () => (skus.length ? skus.reduce((a, s) => a + s.ai_score, 0) / skus.length : 0),
    [skus]
  );

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return skus
      .filter((s) => {
        if (catFilter !== "All" && s.category !== catFilter) return false;
        if (onlyGaps && s.is_ai_ready) return false;
        if (!q) return true;
        return (
          s.sku_id.toLowerCase().includes(q) ||
          s.title.toLowerCase().includes(q) ||
          s.brand.toLowerCase().includes(q)
        );
      })
      .slice(0, 80);
  }, [catFilter, onlyGaps, search, skus]);

  const activeSku = useMemo(() => {
    if (selectedSkuId) {
      const found = skus.find((s) => s.sku_id === selectedSkuId);
      if (found) return found;
    }
    return filtered[0] || skus[0] || null;
  }, [filtered, selectedSkuId, skus]);

  useEffect(() => {
    if (!activeSku) return;
    const seq = ++auditSeqRef.current;
    setLoading(true);
    setError(null);
    auditProduct({
      sku_id: activeSku.sku_id,
      title: activeSku.title,
      brand: activeSku.brand,
      category: activeSku.category,
      price_inr: activeSku.price_inr,
      mrp_inr: activeSku.mrp_inr,
      description: activeSku.description,
      specs_json: parseSpecsSafe(activeSku.specs_json),
      has_json_ld: activeSku.has_json_ld,
      stock_qty: activeSku.stock_qty,
      use_llm: true,
    })
      .then((res) => {
        if (seq === auditSeqRef.current) setAudit(res);
      })
      .catch((err) => {
        if (seq === auditSeqRef.current) {
          setError(err instanceof Error ? err.message : "Audit failed");
        }
      })
      .finally(() => {
        if (seq === auditSeqRef.current) setLoading(false);
      });
  }, [activeSku, auditNonce]);

  const handleUrlAudit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!urlInput.trim()) return;
    const seq = ++auditSeqRef.current;
    setLoading(true);
    setError(null);
    try {
      const res = await auditProduct({ product_url: urlInput.trim(), use_llm: true });
      if (seq === auditSeqRef.current) setAudit(res);
    } catch (err) {
      if (seq === auditSeqRef.current) {
        setError(err instanceof Error ? err.message : "URL scrape failed");
      }
    } finally {
      if (seq === auditSeqRef.current) setLoading(false);
    }
  };

  const handleCopy = async () => {
    if (!audit) return;
    setCopyFailed(false);
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(audit.schema_json_ld_str);
      } else {
        const ta = document.createElement("textarea");
        ta.value = audit.schema_json_ld_str;
        ta.style.position = "fixed";
        ta.style.opacity = "0";
        document.body.appendChild(ta);
        ta.focus();
        ta.select();
        const ok = document.execCommand("copy");
        document.body.removeChild(ta);
        if (!ok) throw new Error("Copy command unavailable");
      }
      setCopied(true);
      setTimeout(() => setCopied(false), 1600);
    } catch {
      setCopyFailed(true);
      setTimeout(() => setCopyFailed(false), 2200);
    }
  };

  const handleDownload = () => {
    if (!audit) return;
    const blob = new Blob([audit.schema_json_ld_str], { type: "application/ld+json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${audit.sku_id.toLowerCase()}_schema.jsonld`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const oldSpecs = useMemo(() => {
    if (!audit) return {};
    return parseSpecsSafe(audit.extracted_product?.specs_json as string | Record<string, unknown>);
  }, [audit]);

  const addedKeys = useMemo(() => {
    if (!audit) return [];
    return Object.entries(audit.structured_specs).filter(([k]) => !(k in oldSpecs));
  }, [audit, oldSpecs]);

  return (
    <div className="space-y-8">
      {/* Calm Atelier Header (open layout, horizontal summary line) */}
      <section className="flex flex-wrap items-end justify-between gap-6 border-b border-ink/[0.08] pb-7">
        <div>
          <div className="inline-flex items-center gap-2 rounded-full bg-lavender/70 px-3 py-1 text-[11px] font-semibold text-lavenderInk">
            <Sparkles className="h-3 w-3" />
            AI-Shelf Optimizer Studio
          </div>
          <h1 className="mt-3 font-display text-[34px] sm:text-[40px] font-bold tracking-[-0.03em] leading-[1.08] text-ink">
            Turn incomplete listings into agent-ready specs.
          </h1>
          <p className="mt-2.5 max-w-[58ch] text-[14.5px] leading-relaxed text-muted">
            Select any product across the 500-SKU catalog or paste a public URL to score five
            discoverability dimensions, rewrite copy factually, and export valid <code className="font-mono text-[12px] text-ink">schema.org/Product</code> markup.
          </p>
        </div>

        <div className="flex items-center gap-7 font-mono tabular-nums">
          <div>
            <div className="font-sans text-[11px] font-medium text-muted">AI-Ready SKUs</div>
            <div className="text-[22px] font-bold text-sage">
              {readyCount} <span className="text-[13px] font-normal text-muted">/ {skus.length}</span>
            </div>
          </div>
          <div className="h-9 w-px bg-ink/[0.1]" />
          <div>
            <div className="font-sans text-[11px] font-medium text-muted">Mean Score</div>
            <div className="text-[22px] font-bold text-ink">{meanScore.toFixed(1)}</div>
          </div>
        </div>
      </section>

      {/* Split Atelier Workspace */}
      <div className="grid grid-cols-1 gap-7 lg:grid-cols-12 items-start">
        {/* Left Rail — Soft Mist Catalog Index */}
        <aside className="lg:col-span-4 rounded-[22px] border border-ink/[0.06] bg-mist/60 overflow-hidden">
          <div className="p-5 space-y-3.5 border-b border-ink/[0.07]">
            <div className="relative">
              <Search className="pointer-events-none absolute left-3.5 top-2.5 h-4 w-4 text-muted" />
              <input
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Search SKU, brand, or product…"
                className="w-full rounded-xl border border-ink/[0.08] bg-white pl-10 pr-3 py-2 text-[13px] text-ink placeholder-muted shadow-sm outline-none focus:border-sage/50"
              />
            </div>

            <div className="flex flex-wrap items-center gap-1.5">
              {["All", "Groceries", "Apparel", "Kitchen", "Electronics"].map((cat) => (
                <button
                  key={cat}
                  type="button"
                  onClick={() => setCatFilter(cat)}
                  className={clsx(
                    "rounded-full px-3 py-1 text-[11.5px] font-medium transition",
                    catFilter === cat
                      ? "bg-sage text-white shadow-sm"
                      : "bg-white/75 text-muted hover:bg-white hover:text-ink"
                  )}
                >
                  {cat}
                </button>
              ))}
              <button
                type="button"
                onClick={() => setOnlyGaps((g) => !g)}
                className={clsx(
                  "ml-auto rounded-full px-3 py-1 text-[11px] font-semibold transition",
                  onlyGaps
                    ? "bg-sand text-sandInk border border-sandInk/15"
                    : "bg-white/75 text-muted border border-ink/[0.07]"
                )}
              >
                {onlyGaps ? "Gaps only" : "All SKUs"}
              </button>
            </div>

            <form onSubmit={handleUrlAudit} className="flex gap-2 pt-0.5">
              <div className="relative flex-1">
                <Globe className="pointer-events-none absolute left-3 top-2.5 h-3.5 w-3.5 text-muted" />
                <input
                  value={urlInput}
                  onChange={(e) => setUrlInput(e.target.value)}
                  placeholder="Paste public product URL…"
                  className="w-full rounded-xl border border-ink/[0.08] bg-white pl-8 pr-2.5 py-2 text-[12px] text-ink placeholder-muted outline-none focus:border-sage/50"
                />
              </div>
              <button
                type="submit"
                disabled={loading || !urlInput.trim()}
                className="shrink-0 rounded-xl bg-ink px-3.5 py-2 text-[12px] font-semibold text-white transition hover:bg-sage disabled:opacity-40"
              >
                Audit
              </button>
            </form>
          </div>

          <div className="max-h-[600px] overflow-y-auto divide-y divide-ink/[0.06] px-2 py-2">
            {filtered.map((sku) => {
              const isActive = activeSku?.sku_id === sku.sku_id;
              const chipStyle =
                sku.ai_score < 45
                  ? "bg-sand text-sandInk"
                  : sku.ai_score < 80
                  ? "bg-lavender text-lavenderInk"
                  : "bg-celadon/60 text-sageDeep";
              return (
                <button
                  key={sku.sku_id}
                  type="button"
                  onClick={() => {
                    onSelectSkuId(sku.sku_id);
                    setAuditNonce((n) => n + 1);
                  }}
                  className={clsx(
                    "flex w-full items-start justify-between gap-3 rounded-xl px-3.5 py-3 text-left transition",
                    isActive ? "bg-white shadow-soft" : "hover:bg-white/55"
                  )}
                >
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-1.5 font-mono text-[10.5px]">
                      <span className={isActive ? "font-bold text-sage" : "font-semibold text-ink"}>
                        {sku.sku_id}
                      </span>
                      <span className="text-muted/50">·</span>
                      <span className="text-muted">{sku.category}</span>
                    </div>
                    <div className="mt-0.5 truncate text-[13px] font-medium text-ink">
                      {sku.title}
                    </div>
                    <div className="mt-1 flex items-center gap-2 font-mono text-[10.5px] text-muted tabular-nums">
                      <span>{formatInr(sku.price_inr)}</span>
                      <span>·</span>
                      <span>{sku.ai_hits_14d} AI hits</span>
                    </div>
                  </div>
                  <span className={clsx("shrink-0 rounded-full px-2.5 py-1 font-mono text-[11px] font-semibold tabular-nums", chipStyle)}>
                    {sku.ai_score.toFixed(1)}
                  </span>
                </button>
              );
            })}
            {filtered.length === 0 && (
              <div className="px-4 py-10 text-center text-[13px] text-muted">
                No SKUs match your current filter.
              </div>
            )}
          </div>
        </aside>

        {/* Right Canvas — Crisp White Studio Sheet */}
        <div className="lg:col-span-8 space-y-6">
          <BentoCard padding="p-7 sm:p-8">
            {error && (
              <div className="mb-4 rounded-xl border border-sandInk/20 bg-sand px-4 py-3 text-[13px] text-sandInk">
                {error}
              </div>
            )}

            {loading && !audit ? (
              <div className="flex h-[240px] items-center justify-center gap-2.5 text-[13.5px] text-muted">
                <Loader2 className="h-4 w-4 animate-spin text-sage" />
                Auditing listing and generating JSON-LD…
              </div>
            ) : audit ? (
              <>
                <div className="flex flex-wrap items-start justify-between gap-4 border-b border-ink/[0.07] pb-5">
                  <div>
                    <div className="flex flex-wrap items-center gap-2 font-mono text-[11px]">
                      <span className="font-semibold text-sage">{audit.sku_id}</span>
                      <span className="text-ink/20">/</span>
                      <span className="text-muted">{audit.source}</span>
                      <span className="rounded-full bg-mist px-2.5 py-0.5 text-[10px] font-semibold text-sageDeep">
                        {audit.cache_hit ? "Cache Hit" : "Fresh"} · {audit.optimization_latency_ms.toFixed(1)} ms
                      </span>
                    </div>
                    <h2 className="mt-2 font-display text-[22px] sm:text-[24px] font-bold tracking-[-0.025em] text-ink">
                      {audit.optimized_title}
                    </h2>
                  </div>

                  <div className="rounded-2xl bg-mist px-4 py-2.5 text-right font-mono tabular-nums">
                    <div className="font-sans text-[10px] font-semibold uppercase tracking-[0.1em] text-muted">
                      Score Uplift
                    </div>
                    <div className="text-[20px] font-bold text-sage">
                      +{audit.score_delta.toFixed(1)} pts
                    </div>
                  </div>
                </div>

                {/* Sculptural Radial Rings + 5-Dimension Attainment */}
                <div className="mt-7 grid grid-cols-1 gap-8 md:grid-cols-12 items-center">
                  <div className="md:col-span-5 flex items-center justify-center gap-4">
                    <ScoreRing
                      score={audit.score_before.total_score}
                      label="Before"
                      grade={audit.score_before.grade}
                      stroke={audit.score_before.total_score < 45 ? "#B46B49" : "#6B61B8"}
                      track={audit.score_before.total_score < 45 ? "#F2E6D9" : "#DCD9F5"}
                    />
                    <span className="text-[20px] text-muted/50">→</span>
                    <ScoreRing
                      score={audit.score_after.total_score}
                      label="After"
                      grade={audit.score_after.grade}
                      stroke="#477D69"
                      track="#E8EFE9"
                    />
                  </div>

                  <div className="md:col-span-7 space-y-3.5">
                    {audit.score_after.dimensions.map((dAfter, idx) => {
                      const dBefore = audit.score_before.dimensions[idx];
                      const bPct = (dBefore.score / dBefore.max_score) * 100;
                      const aPct = (dAfter.score / dAfter.max_score) * 100;
                      return (
                        <div key={dAfter.name}>
                          <div className="mb-1 flex justify-between text-[12px]">
                            <span className="font-medium text-ink">{dAfter.name}</span>
                            <span className="font-mono tabular-nums text-[11.5px]">
                              <span className="text-muted">{dBefore.score.toFixed(0)}</span>
                              <span className="mx-1.5 text-ink/25">→</span>
                              <span className="font-semibold text-sage">
                                {dAfter.score.toFixed(0)}/{dAfter.max_score}
                              </span>
                            </span>
                          </div>
                          <div className="relative h-2 w-full rounded-full bg-mist overflow-hidden">
                            <motion.div
                              initial={{ width: 0 }}
                              animate={{ width: `${aPct}%` }}
                              transition={{ duration: 0.55 }}
                              className="absolute inset-y-0 left-0 rounded-full bg-sage"
                            />
                            <div
                              style={{ width: `${bPct}%` }}
                              className="absolute inset-y-0 left-0 rounded-full bg-[#D9B89C]"
                            />
                          </div>
                        </div>
                      );
                    })}
                    <div className="pt-2 flex items-center justify-between border-t border-ink/[0.06] text-[12px]">
                      <span className="text-muted">AI Agent Recommendation Probability</span>
                      <span className="font-mono font-semibold tabular-nums">
                        <span className="text-sandInk">
                          {Math.round(audit.agent_evaluation.recommendation_probability_before * 100)}%
                        </span>
                        <span className="mx-1.5 text-muted/60">→</span>
                        <span className="text-sage">
                          {Math.round(audit.agent_evaluation.recommendation_probability_after * 100)}%
                        </span>
                      </span>
                    </div>
                  </div>
                </div>
              </>
            ) : null}
          </BentoCard>

          {audit && (
            <div className="grid grid-cols-1 gap-6 xl:grid-cols-2">
              {/* Editorial Copy & Attribute Diff */}
              <BentoCard padding="p-6">
                <div className="mb-4 flex items-center justify-between">
                  <h3 className="font-display text-[16px] font-semibold text-ink">
                    Semantic Copy &amp; Spec Diff
                  </h3>
                  <span className="rounded-full bg-mist px-2.5 py-0.5 font-mono text-[10.5px] font-semibold text-sage">
                    +{addedKeys.length} attributes
                  </span>
                </div>

                <div className="space-y-3 text-[12.5px] leading-relaxed">
                  <div className="rounded-xl bg-sand/70 border border-sandInk/10 px-4 py-3 text-sandInk">
                    <div className="mb-1 font-mono text-[10px] font-semibold uppercase tracking-wider opacity-75">
                      − Before
                    </div>
                    {String(audit.extracted_product.description || "(empty description)")}
                  </div>
                  <div className="rounded-xl bg-mist/90 border border-sage/15 px-4 py-3 text-ink">
                    <div className="mb-1 font-mono text-[10px] font-semibold uppercase tracking-wider text-sage">
                      + After (agent-ready)
                    </div>
                    {audit.optimized_description}
                  </div>
                </div>

                <div className="mt-4 max-h-[195px] overflow-y-auto divide-y divide-ink/[0.06] border-t border-ink/[0.06]">
                  {addedKeys.map(([k, v]) => (
                    <div key={k} className="flex items-center justify-between gap-2 py-2 font-mono text-[11px]">
                      <span className="text-sage font-medium">+ {k}</span>
                      <span className="truncate text-ink/80 tabular-nums">{String(v)}</span>
                    </div>
                  ))}
                  {addedKeys.length === 0 && (
                    <div className="py-4 text-[12px] text-muted">
                      All factual attributes already present; JSON-LD &amp; copy enhanced.
                    </div>
                  )}
                </div>
              </BentoCard>

              {/* Refined Light JSON-LD Sheet */}
              <BentoCard padding="p-6">
                <div className="mb-4 flex items-center justify-between gap-2">
                  <div>
                    <h3 className="font-display text-[16px] font-semibold text-ink">
                      Structured JSON-LD
                    </h3>
                    <div className="font-mono text-[10px] text-muted">schema.org/Product</div>
                  </div>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={handleCopy}
                      className="inline-flex items-center gap-1.5 rounded-full bg-sage px-3.5 py-1.5 text-[11.5px] font-semibold text-white shadow-sm transition hover:bg-sageDeep"
                    >
                      {copied ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
                      {copied ? "Copied" : copyFailed ? "Copy failed" : "Copy"}
                    </button>
                    <button
                      type="button"
                      onClick={handleDownload}
                      className="inline-flex items-center justify-center rounded-full border border-ink/12 bg-white p-1.5 text-ink transition hover:border-sage/40"
                      title="Download .jsonld"
                    >
                      <Download className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </div>
                <LightHighlightedJson code={audit.schema_json_ld_str} />
              </BentoCard>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
