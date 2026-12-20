"use client";

import { useMemo, useState } from "react";
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import type { CatalogSku, RoiBaseline, SqlQueriesResponse, TrafficMetrics } from "@/lib/api";
import { formatCompact, formatInr, formatInrCrores } from "@/lib/format";
import { BentoCard } from "./BentoCard";

interface Props {
  baseline: RoiBaseline | null;
  metrics: TrafficMetrics | null;
  skus: CatalogSku[];
  diagnostics: SqlQueriesResponse["model_diagnostics"] | null;
}

export function ViewCfoSimulator({ baseline, metrics, skus, diagnostics }: Props) {
  const defaultBlock = Math.round(
    (baseline?.assumptions?.scraper_block_rate ?? 0.98) * 100
  );
  const [monthlyTraffic, setMonthlyTraffic] = useState(2_000_000);
  const [aovInr, setAovInr] = useState(2_800);
  const [pctOptimized, setPctOptimized] = useState(75);
  const [blockRate, setBlockRate] = useState(Math.min(100, Math.max(50, defaultBlock)));
  const [grossMarginPct, setGrossMarginPct] = useState(28);
  const [egressRate, setEgressRate] = useState(baseline?.assumptions?.egress_cost_inr_per_gb ?? 7.5);

  const calc = useMemo(() => {
    const funnel = metrics?.funnel || [];
    const sRow = funnel.find((r) => r.traffic_type === "Hostile_Scraper");
    const hRow = funnel.find((r) => r.traffic_type === "Human_Shopper");
    const aRow = funnel.find((r) => r.traffic_type === "Friendly_AI_Agent");

    const scraperSessionsObs = Number(sRow?.total_sessions || 0);
    const humanSessionsObs = Number(hRow?.total_sessions || 0);
    const aiSessionsObs = Number(aRow?.total_sessions || baseline?.ai_sessions || 0);
    const totalSessionsObs = Math.max(scraperSessionsObs + humanSessionsObs + aiSessionsObs, 1);

    const scraperSessionShare = scraperSessionsObs > 0 ? scraperSessionsObs / totalSessionsObs : 0;
    const aiSessionShare = aiSessionsObs > 0 ? aiSessionsObs / totalSessionsObs : 0;
    const humanSessionShare = Math.max(0, 1 - scraperSessionShare - aiSessionShare);
    const humanCvr = Number(hRow?.session_cvr_pct ?? 0) / 100;

    const scraperReqsObs = Number(sRow?.total_events || baseline?.scraper_requests || 0);
    const scraperReqsPerSess = scraperSessionsObs > 0 ? scraperReqsObs / scraperSessionsObs : 0;
    const scraperBytesPerReq =
      scraperReqsObs > 0
        ? ((baseline?.scraper_egress_gb || 0) * 1_073_741_824) / scraperReqsObs
        : 0;

    const aiReqsPerSess =
      aiSessionsObs > 0
        ? Number(aRow?.total_events || baseline?.ai_requests || 0) / aiSessionsObs
        : 0;
    const readyCvr = baseline?.empirical_ready_cvr ?? 0;
    const gapCvr = baseline?.empirical_gap_cvr ?? 0;
    const gapShare =
      (baseline?.gap_skus_total ?? 0) / Math.max(baseline?.skus_total ?? 1, 1);
    const humanFpr =
      diagnostics?.human_false_positive_rate ??
      baseline?.assumptions?.human_false_positive_rate ??
      0;
    const computeRate = baseline?.assumptions?.origin_compute_inr_per_1k_req ?? 1.2;

    const optFrac = pctOptimized / 100;
    const blkFrac = blockRate / 100;
    const margin = grossMarginPct / 100;
    const capture = 0.75;

    const mScraperReqs = monthlyTraffic * scraperSessionShare * scraperReqsPerSess;
    const mScraperGb = (mScraperReqs * scraperBytesPerReq) / 1_073_741_824;
    const mScraperEgressSav = mScraperGb * blkFrac * egressRate;
    const mScraperComputeSav = ((mScraperReqs * blkFrac) / 1000) * computeRate;

    const mAiSessions = monthlyTraffic * aiSessionShare;
    const mAiGapSessions = mAiSessions * gapShare;
    const mAiGapReqs = mAiGapSessions * aiReqsPerSess;
    const bytesDelta = Math.max(
      0,
      (baseline?.gap_avg_payload_bytes ?? 68000) - (baseline?.ready_avg_payload_bytes ?? 5800)
    );
    const mAiFeedGb = (mAiGapReqs * optFrac * bytesDelta) / 1_073_741_824;
    const mAiFeedSav = mAiFeedGb * egressRate;

    const annualInfraSav = (mScraperEgressSav + mScraperComputeSav + mAiFeedSav) * 12;
    const annualTbSaved = ((mScraperGb * blkFrac) + mAiFeedGb) * 12 / 1024;

    const cvrLift = Math.max(0, readyCvr - gapCvr) * capture;
    const mIncOrders = mAiGapSessions * optFrac * cvrLift;
    const mIncGmv = mIncOrders * aovInr;
    const annualIncGmv = mIncGmv * 12;
    const annualIncProfit = annualIncGmv * margin;

    const mHumanGmv = monthlyTraffic * humanSessionShare * humanCvr * aovInr;
    const annualFpRisk = mHumanGmv * humanFpr * 12;

    const mBaselineAiGmv =
      (mAiSessions * (1 - gapShare) * readyCvr + mAiGapSessions * gapCvr) * aovInr;
    const annualNetProfit = annualInfraSav + annualIncProfit - annualFpRisk;

    const eSavCr = (mScraperEgressSav * 12) / 1e7;
    const cSavCr = ((mScraperComputeSav + mAiFeedSav) * 12) / 1e7;
    const aiGpCr = annualIncProfit / 1e7;
    const fpCr = annualFpRisk / 1e7;
    const netCr = annualNetProfit / 1e7;

    const waterfall = [
      { name: "Scraper\nEgress", base: 0, delta: eSavCr, label: eSavCr, color: "#B7D8C8" },
      { name: "Compute &\nJSON Feed", base: eSavCr, delta: cSavCr, label: cSavCr, color: "#7CB09A" },
      { name: "AI Gross\nProfit", base: eSavCr + cSavCr, delta: aiGpCr, label: aiGpCr, color: "#8B82D0" },
      { name: "Human\nFP Risk", base: Math.max(0, netCr), delta: fpCr, label: -fpCr, color: "#C68462" },
      { name: "Net Annual\nImpact", base: 0, delta: Math.max(0, netCr), label: netCr, color: "#477D69" },
    ];

    let cumBase = 0;
    let cumOpt = 0;
    const monthlyCurve = Array.from({ length: 12 }, (_, idx) => {
      const ramp = 0.25 + (0.75 * idx) / 11;
      cumBase += mBaselineAiGmv / 1e7;
      cumOpt += (mBaselineAiGmv + mIncGmv * ramp) / 1e7;
      return {
        month: `M${idx + 1}`,
        baseline: Number(cumBase.toFixed(2)),
        optimized: Number(cumOpt.toFixed(2)),
      };
    });

    return {
      readyCvr,
      gapCvr,
      annualInfraSav,
      annualTbSaved,
      annualIncGmv,
      annualIncOrders: mIncOrders * 12,
      annualNetProfit,
      monthlyCombined: (annualInfraSav + annualIncGmv) / 12,
      waterfall,
      monthlyCurve,
    };
  }, [aovInr, baseline, blockRate, diagnostics, egressRate, grossMarginPct, metrics, monthlyTraffic, pctOptimized]);

  const topGapSkus = useMemo(() => {
    return skus
      .filter((s) => !s.is_ai_ready && s.stock_qty > 0)
      .map((s) => ({
        ...s,
        roiPriority:
          (s.ai_hits_14d + 1) * ((100 - s.ai_score) / 100) * Math.sqrt(s.price_inr),
      }))
      .sort((a, b) => b.roiPriority - a.roiPriority)
      .slice(0, 10);
  }, [skus]);

  return (
    <div className="space-y-12">
      {/* Opening Asymmetric Financial Brief (no 4-box cookie cutter!) */}
      <section className="grid grid-cols-1 gap-8 lg:grid-cols-12 lg:items-end border-b border-ink/[0.08] pb-10">
        <div className="lg:col-span-6">
          <div className="inline-flex items-center gap-2 rounded-full bg-sand px-3 py-1 text-[11px] font-semibold text-sandInk">
            Financial Impact &amp; Backtest Model
          </div>
          <h1 className="mt-4 font-display text-[36px] sm:text-[42px] font-bold tracking-[-0.03em] leading-[1.07] text-ink">
            Quantify every rupee saved and earned.
          </h1>
          <p className="mt-3 max-w-[52ch] text-[14.5px] leading-relaxed text-muted">
            Grounded directly in observed DuckDB conversion cohorts — AI agents convert at{" "}
            <span className="font-semibold text-ink">{(calc.readyCvr * 100).toFixed(1)}%</span> on ready
            listings versus{" "}
            <span className="font-semibold text-ink">{(calc.gapCvr * 100).toFixed(1)}%</span> on incomplete
            SKUs (<span className="font-semibold text-sage">{(calc.readyCvr / Math.max(calc.gapCvr, 1e-4)).toFixed(2)}× lift</span>).
          </p>
        </div>

        <div className="lg:col-span-6 rounded-[24px] bg-white border border-ink/[0.07] shadow-soft p-7 sm:p-8">
          <div className="text-[11.5px] font-semibold uppercase tracking-[0.12em] text-muted">
            Projected Annual Net Profit Impact
          </div>
          <div className="mt-2 font-display text-[44px] sm:text-[52px] font-bold leading-none tracking-[-0.035em] text-sage tabular-nums">
            {formatInrCrores(calc.annualNetProfit)}
          </div>

          <div className="mt-6 grid grid-cols-3 gap-4 border-t border-ink/[0.07] pt-5 font-mono tabular-nums">
            <div>
              <div className="font-sans text-[11px] font-medium text-muted">Server Savings</div>
              <div className="mt-1 text-[16px] font-semibold text-ink">
                {formatInrCrores(calc.annualInfraSav)}
              </div>
              <div className="text-[10.5px] text-muted">{calc.annualTbSaved.toFixed(1)} TB / yr</div>
            </div>
            <div className="border-l border-ink/[0.08] pl-4">
              <div className="font-sans text-[11px] font-medium text-muted">Incremental GMV</div>
              <div className="mt-1 text-[16px] font-semibold text-ink">
                {formatInrCrores(calc.annualIncGmv)}
              </div>
              <div className="text-[10.5px] text-muted">
                {formatCompact(Math.round(calc.annualIncOrders))} orders
              </div>
            </div>
            <div className="border-l border-ink/[0.08] pl-4">
              <div className="font-sans text-[11px] font-medium text-muted">Monthly Combined</div>
              <div className="mt-1 text-[16px] font-semibold text-ink">
                {formatInrCrores(calc.monthlyCombined)}
              </div>
              <div className="text-[10.5px] text-muted">at {grossMarginPct}% margin</div>
            </div>
          </div>
        </div>
      </section>

      {/* Soft Mist Control Band */}
      <section className="rounded-[24px] bg-mist/75 border border-ink/[0.06] p-6 sm:p-8">
        <div className="mb-6 flex flex-wrap items-center justify-between gap-2">
          <h2 className="font-display text-[18px] font-semibold text-ink">
            Model Assumptions
          </h2>
          <span className="text-[12px] text-muted">
            Instant client recalculation — adjust sliders to stress-test scale
          </span>
        </div>

        <div className="grid grid-cols-1 gap-x-10 gap-y-6 md:grid-cols-2 xl:grid-cols-3">
          <div>
            <div className="mb-2.5 flex justify-between text-[13px]">
              <span className="font-medium text-ink">Monthly Traffic</span>
              <span className="font-mono font-semibold text-sage tabular-nums">
                {(monthlyTraffic / 1e6).toFixed(2)}M sessions
              </span>
            </div>
            <input
              type="range"
              min={100_000}
              max={10_000_000}
              step={100_000}
              value={monthlyTraffic}
              onChange={(e) => setMonthlyTraffic(Number(e.target.value))}
              className="studio-slider"
            />
          </div>

          <div>
            <div className="mb-2.5 flex justify-between text-[13px]">
              <span className="font-medium text-ink">Average Order Value</span>
              <span className="font-mono font-semibold text-ink tabular-nums">{formatInr(aovInr)}</span>
            </div>
            <input
              type="range"
              min={300}
              max={15_000}
              step={100}
              value={aovInr}
              onChange={(e) => setAovInr(Number(e.target.value))}
              className="studio-slider"
            />
          </div>

          <div>
            <div className="mb-2.5 flex justify-between text-[13px]">
              <span className="font-medium text-ink">Gap Catalog Optimized</span>
              <span className="font-mono font-semibold text-lavenderInk tabular-nums">{pctOptimized}%</span>
            </div>
            <input
              type="range"
              min={0}
              max={100}
              step={5}
              value={pctOptimized}
              onChange={(e) => setPctOptimized(Number(e.target.value))}
              className="studio-slider slider-lavender"
            />
          </div>

          <div>
            <div className="mb-2.5 flex justify-between text-[13px]">
              <span className="font-medium text-ink">Scraper Block Rate</span>
              <span className="font-mono font-semibold text-sandInk tabular-nums">{blockRate}%</span>
            </div>
            <input
              type="range"
              min={50}
              max={100}
              step={1}
              value={blockRate}
              onChange={(e) => setBlockRate(Number(e.target.value))}
              className="studio-slider slider-warm"
            />
          </div>

          <div>
            <div className="mb-2.5 flex justify-between text-[13px]">
              <span className="font-medium text-ink">Gross Margin</span>
              <span className="font-mono font-semibold text-ink tabular-nums">{grossMarginPct}%</span>
            </div>
            <input
              type="range"
              min={10}
              max={60}
              step={1}
              value={grossMarginPct}
              onChange={(e) => setGrossMarginPct(Number(e.target.value))}
              className="studio-slider"
            />
          </div>

          <div>
            <div className="mb-2.5 flex justify-between text-[13px]">
              <span className="font-medium text-ink">CDN Egress Rate</span>
              <span className="font-mono font-semibold text-ink tabular-nums">₹{egressRate.toFixed(1)} / GB</span>
            </div>
            <input
              type="range"
              min={2}
              max={25}
              step={0.5}
              value={egressRate}
              onChange={(e) => setEgressRate(Number(e.target.value))}
              className="studio-slider"
            />
          </div>
        </div>
      </section>

      {/* Waterfall + 12-Month Projection */}
      <div className="grid grid-cols-1 gap-7 lg:grid-cols-12">
        <BentoCard className="lg:col-span-5" padding="p-6 sm:p-7">
          <div className="mb-4 flex items-center justify-between">
            <div>
              <div className="font-mono text-[10px] uppercase tracking-[0.12em] text-muted">Value Bridge</div>
              <h3 className="mt-0.5 font-display text-[19px] font-semibold text-ink">
                Annual net impact (₹ Cr)
              </h3>
            </div>
          </div>
          <div className="h-[290px] w-full">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={calc.waterfall} margin={{ top: 12, right: 8, left: -10, bottom: 10 }}>
                <CartesianGrid stroke="#E8ECE7" strokeDasharray="3 3" vertical={false} />
                <XAxis dataKey="name" tick={{ fill: "#77847B", fontSize: 10.5, fontFamily: "var(--font-sans)" }} axisLine={false} tickLine={false} interval={0} />
                <YAxis tick={{ fill: "#77847B", fontSize: 10.5, fontFamily: "var(--font-mono)" }} axisLine={false} tickLine={false} tickFormatter={(v) => `₹${v}`} />
                <ReferenceLine y={0} stroke="#CBD3CC" />
                <Tooltip
                  formatter={(_v, _n, item) => [`₹${Number(item.payload.label).toFixed(2)} Cr`, "Contribution"]}
                  contentStyle={{
                    backgroundColor: "#FFFFFF",
                    border: "1px solid #E1E5DF",
                    borderRadius: "12px",
                    boxShadow: "0 10px 28px -10px rgba(39,59,51,0.16)",
                    color: "#273B33",
                    fontFamily: "var(--font-mono)",
                    fontSize: "11.5px",
                  }}
                />
                <Bar dataKey="base" stackId="wf" fill="transparent" isAnimationActive={false} />
                <Bar dataKey="delta" stackId="wf" radius={[6, 6, 3, 3]} animationDuration={260}>
                  {calc.waterfall.map((entry, idx) => (
                    <Cell key={`wf-${idx}`} fill={entry.color} />
                  ))}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>
        </BentoCard>

        <BentoCard className="lg:col-span-7" padding="p-6 sm:p-7">
          <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
            <div>
              <div className="font-mono text-[10px] uppercase tracking-[0.12em] text-muted">12-Month Backtest</div>
              <h3 className="mt-0.5 font-display text-[19px] font-semibold text-ink">
                Cumulative AI-commerce GMV curve
              </h3>
            </div>
            <div className="flex items-center gap-4 text-[11.5px] font-medium text-muted">
              <span className="flex items-center gap-1.5"><span className="h-2 w-2 rounded-full bg-muted/60" />Baseline</span>
              <span className="flex items-center gap-1.5"><span className="h-2 w-2 rounded-full bg-sage" />With Aegis</span>
            </div>
          </div>
          <div className="h-[290px] w-full">
            <ResponsiveContainer width="100%" height="100%">
              <AreaChart data={calc.monthlyCurve} margin={{ top: 12, right: 12, left: -10, bottom: 10 }}>
                <defs>
                  <linearGradient id="cfoSageFill" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="5%" stopColor="#B7D8C8" stopOpacity={0.78} />
                    <stop offset="95%" stopColor="#E8EFE9" stopOpacity={0.12} />
                  </linearGradient>
                </defs>
                <CartesianGrid stroke="#E8ECE7" strokeDasharray="3 3" vertical={false} />
                <XAxis dataKey="month" tick={{ fill: "#77847B", fontSize: 11, fontFamily: "var(--font-mono)" }} axisLine={false} tickLine={false} />
                <YAxis tick={{ fill: "#77847B", fontSize: 10.5, fontFamily: "var(--font-mono)" }} axisLine={false} tickLine={false} tickFormatter={(v) => `₹${v}Cr`} />
                <Tooltip
                  formatter={(val, name) => [`₹${Number(val).toFixed(2)} Cr`, name]}
                  contentStyle={{
                    backgroundColor: "#FFFFFF",
                    border: "1px solid #E1E5DF",
                    borderRadius: "12px",
                    boxShadow: "0 10px 28px -10px rgba(39,59,51,0.16)",
                    color: "#273B33",
                    fontFamily: "var(--font-mono)",
                    fontSize: "11.5px",
                  }}
                />
                <Area type="monotone" dataKey="baseline" stroke="#77847B" strokeDasharray="4 4" strokeWidth={2} fill="transparent" name="Baseline GMV" animationDuration={260} />
                <Area type="monotone" dataKey="optimized" stroke="#477D69" strokeWidth={2.6} fill="url(#cfoSageFill)" name="Optimized GMV" animationDuration={260} />
              </AreaChart>
            </ResponsiveContainer>
          </div>
        </BentoCard>
      </div>

      {/* Borderless Editorial Remediation Ledger */}
      <section className="space-y-4">
        <div className="flex flex-wrap items-end justify-between gap-2 border-b border-ink/[0.08] pb-3">
          <h3 className="font-display text-[20px] font-semibold text-ink">
            Top 10 priority SKUs for remediation
          </h3>
          <span className="text-[12px] text-muted">
            In-stock products ranked by AI demand × headroom × √price
          </span>
        </div>

        <div className="overflow-x-auto rounded-2xl border border-ink/[0.07] bg-white shadow-soft">
          <table className="w-full text-left text-[13px] tabular-nums">
            <thead className="border-b border-ink/[0.07] bg-alabaster/80 text-[11px] font-semibold uppercase tracking-[0.06em] text-muted">
              <tr>
                <th className="px-5 py-3.5">SKU</th>
                <th className="px-5 py-3.5">Product</th>
                <th className="px-5 py-3.5">Category</th>
                <th className="px-5 py-3.5 text-right">Price</th>
                <th className="px-5 py-3.5 text-right">AI Hits</th>
                <th className="px-5 py-3.5">Current Score</th>
                <th className="px-5 py-3.5 text-right">Priority</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-ink/[0.06]">
              {topGapSkus.map((s) => (
                <tr key={s.sku_id} className="transition-colors hover:bg-mist/40">
                  <td className="px-5 py-3.5 font-mono text-[12px] font-semibold text-sage">{s.sku_id}</td>
                  <td className="px-5 py-3.5 font-medium text-ink max-w-[300px] truncate">{s.title}</td>
                  <td className="px-5 py-3.5 text-muted">{s.category}</td>
                  <td className="px-5 py-3.5 text-right font-mono text-[12px] text-ink">{formatInr(s.price_inr)}</td>
                  <td className="px-5 py-3.5 text-right font-mono text-[12px] text-ink">{s.ai_hits_14d}</td>
                  <td className="px-5 py-3.5">
                    <div className="flex items-center gap-2.5">
                      <div className="h-1.5 w-20 rounded-full bg-sand overflow-hidden">
                        <div style={{ width: `${s.ai_score}%` }} className="h-full rounded-full bg-[#B46B49]" />
                      </div>
                      <span className="font-mono text-[11.5px] font-semibold text-sandInk">{s.ai_score.toFixed(1)}</span>
                    </div>
                  </td>
                  <td className="px-5 py-3.5 text-right font-mono text-[12px] font-semibold text-sage">
                    {s.roiPriority.toFixed(1)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
