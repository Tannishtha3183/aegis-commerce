"use client";

import clsx from "clsx";
import { motion } from "framer-motion";
import {
  ArrowRight,
  Bot,
  Pause,
  Play,
  ShieldAlert,
  UserCheck,
  Zap,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import {
  Area,
  AreaChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import {
  predictSession,
  type SessionPrediction,
  type SessionTelemetryPayload,
  type SqlQueriesResponse,
  type TrafficMetrics,
} from "@/lib/api";
import { classMeta, formatCompact, formatInrCrores } from "@/lib/format";
import { BentoCard } from "./BentoCard";

interface StreamEvent {
  id: string;
  ts: string;
  agent: string;
  endpoint: string;
  intervalMs: number;
  payloadKb: number;
  cls: "Friendly_AI_Agent" | "Hostile_Scraper" | "Human_Shopper";
  action: string;
  infMs: number;
  spoofed?: boolean;
}

const STREAM_TEMPLATES: Array<Omit<StreamEvent, "id" | "ts" | "infMs">> = [
  { agent: "ChatGPT-User/1.0", endpoint: "/api/v1/product/SKU-0142/specs", intervalMs: 740, payloadKb: 4.8, cls: "Friendly_AI_Agent", action: "JSON Feed" },
  { agent: "python-requests/2.31", endpoint: "/product/SKU-0088", intervalMs: 42, payloadKb: 164.2, cls: "Hostile_Scraper", action: "Tarpit" },
  { agent: "Chrome/126 (Android)", endpoint: "/category/electronics", intervalMs: 5820, payloadKb: 132.4, cls: "Human_Shopper", action: "Allow" },
  { agent: "PerplexityBot/1.0", endpoint: "/product/SKU-0215/schema.jsonld", intervalMs: 910, payloadKb: 3.1, cls: "Friendly_AI_Agent", action: "JSON Feed" },
  { agent: "Chrome/125 (Spoofed)", endpoint: "/product/SKU-0319", intervalMs: 56, payloadKb: 178.5, cls: "Hostile_Scraper", action: "Block", spoofed: true },
  { agent: "OAI-SearchBot/1.0", endpoint: "/api/v1/product/SKU-0041/specs", intervalMs: 1120, payloadKb: 5.4, cls: "Friendly_AI_Agent", action: "JSON Feed" },
  { agent: "Scrapy/2.11.2", endpoint: "/product/SKU-0112/reviews", intervalMs: 31, payloadKb: 192.0, cls: "Hostile_Scraper", action: "Block" },
  { agent: "Safari/17.5 (iOS)", endpoint: "/cart/add", intervalMs: 8400, payloadKb: 6.2, cls: "Human_Shopper", action: "Allow" },
  { agent: "AmazonRufus/1.0", endpoint: "/checkout", intervalMs: 680, payloadKb: 2.9, cls: "Friendly_AI_Agent", action: "JSON Feed" },
  { agent: "Go-http-client/2.0", endpoint: "/product/SKU-0404", intervalMs: 64, payloadKb: 149.7, cls: "Hostile_Scraper", action: "Tarpit" },
  { agent: "Chrome/126 (Win64)", endpoint: "/product/SKU-0277", intervalMs: 6340, payloadKb: 121.8, cls: "Human_Shopper", action: "Allow" },
  { agent: "HeadlessChrome/124", endpoint: "/product/SKU-0019", intervalMs: 49, payloadKb: 185.1, cls: "Hostile_Scraper", action: "Block" },
];

const FIREWALL_PRESETS: Array<{
  id: string;
  title: string;
  subtitle: string;
  badge: string;
  tone: "warm" | "lavender" | "mist";
  payload: SessionTelemetryPayload;
}> = [
  {
    id: "stealth-scraper",
    title: "Stealth Scraper",
    subtitle: "Spoofed Chrome UA sweeping /product/ every 62ms with zero cart intent.",
    badge: "0% cart · spoofed UA",
    tone: "warm",
    payload: {
      session_id: "PLAYGROUND-SCRAPER",
      requests_per_minute: 880,
      endpoint_entropy: 5.3,
      avg_request_interval_ms: 62,
      cart_progression_ratio: 0.0,
      ua_signature_score: 0.0,
      event_count: 48,
      avg_payload_bytes: 152000,
      product_endpoint_ratio: 1.0,
      structured_endpoint_ratio: 0.0,
    },
  },
  {
    id: "chatgpt-agent",
    title: "ChatGPT Shopping Agent",
    subtitle: "Structured JSON-LD and specs consumer with high purchase conversion.",
    badge: "18% CVR · lean JSON",
    tone: "lavender",
    payload: {
      session_id: "PLAYGROUND-AI-AGENT",
      requests_per_minute: 58,
      endpoint_entropy: 1.2,
      avg_request_interval_ms: 960,
      cart_progression_ratio: 0.5,
      ua_signature_score: 1.0,
      event_count: 5,
      avg_payload_bytes: 5400,
      product_endpoint_ratio: 0.2,
      structured_endpoint_ratio: 0.6,
    },
  },
  {
    id: "organic-mobile",
    title: "Organic Mobile Shopper",
    subtitle: "Natural browsing cadence across home, category pages, and cart.",
    badge: "Android · organic",
    tone: "mist",
    payload: {
      session_id: "PLAYGROUND-HUMAN",
      requests_per_minute: 7,
      endpoint_entropy: 2.3,
      avg_request_interval_ms: 7400,
      cart_progression_ratio: 0.5,
      ua_signature_score: 0.0,
      event_count: 7,
      avg_payload_bytes: 128000,
      product_endpoint_ratio: 0.4,
      structured_endpoint_ratio: 0.0,
    },
  },
];

function nowTimeStr() {
  return new Date().toISOString().slice(11, 19);
}

interface Props {
  metrics: TrafficMetrics | null;
  diagnostics: SqlQueriesResponse["model_diagnostics"] | null;
  onJumpStudio: () => void;
}

export function ViewEdgeTelemetry({ metrics, diagnostics, onJumpStudio }: Props) {
  const [streamPaused, setStreamPaused] = useState(false);
  const [chartMode, setChartMode] = useState<"events" | "revenue">("events");
  const [stream, setStream] = useState<StreamEvent[]>(() =>
    STREAM_TEMPLATES.slice(0, 7).map((tpl, i) => ({
      ...tpl,
      id: `init-${i}`,
      ts: `12:${String(40 + i).padStart(2, "0")}:0${i}`,
      infMs: Number((0.42 + (i % 4) * 0.14).toFixed(2)),
    }))
  );
  const tickRef = useRef(7);

  const [selectedPreset, setSelectedPreset] = useState<string>("stealth-scraper");
  const [telemetry, setTelemetry] = useState<SessionTelemetryPayload>(
    FIREWALL_PRESETS[0].payload
  );
  const [prediction, setPrediction] = useState<SessionPrediction | null>(null);
  const [predicting, setPredicting] = useState(false);
  const predSeqRef = useRef(0);

  useEffect(() => {
    if (streamPaused) return;
    const timer = window.setInterval(() => {
      const tpl = STREAM_TEMPLATES[tickRef.current % STREAM_TEMPLATES.length];
      tickRef.current += 1;
      const evt: StreamEvent = {
        ...tpl,
        id: `evt-${tickRef.current}`,
        ts: nowTimeStr(),
        intervalMs: Math.max(15, Math.round(tpl.intervalMs * (0.88 + Math.random() * 0.24))),
        infMs: Number((0.38 + Math.random() * 0.55).toFixed(2)),
      };
      setStream((prev) => [evt, ...prev].slice(0, 8));
    }, 1250);
    return () => window.clearInterval(timer);
  }, [streamPaused]);

  useEffect(() => {
    const seq = ++predSeqRef.current;
    const handle = window.setTimeout(async () => {
      setPredicting(true);
      try {
        const res = await predictSession(telemetry);
        if (seq === predSeqRef.current) setPrediction(res);
      } catch {
        /* ignore transient offline state */
      } finally {
        if (seq === predSeqRef.current) setPredicting(false);
      }
    }, 80);
    return () => {
      window.clearTimeout(handle);
    };
  }, [telemetry]);

  const kpis = metrics?.headline_kpis;
  const bwRows = metrics?.bandwidth_vs_ai_roi || [];
  const funnelRows = metrics?.funnel || [];

  const scraperBw = bwRows.find((r) => r.traffic_type === "Hostile_Scraper");
  const aiBw = bwRows.find((r) => r.traffic_type === "Friendly_AI_Agent");
  const humanBw = bwRows.find((r) => r.traffic_type === "Human_Shopper");
  const totalSessions = funnelRows.reduce((acc, r) => acc + (r.total_sessions || 0), 0);

  const dailySeries = useMemo(() => {
    const cohorts = metrics?.daily_cohorts || [];
    const byDate = new Map<
      string,
      { date: string; ai: number; human: number; scraper: number; aiRev: number; humanRev: number }
    >();
    for (const row of cohorts) {
      const key = String(row.cohort_date).slice(5, 10);
      const curr = byDate.get(key) || {
        date: key,
        ai: 0,
        human: 0,
        scraper: 0,
        aiRev: 0,
        humanRev: 0,
      };
      if (row.traffic_type === "Friendly_AI_Agent") {
        curr.ai += Number(row.cohort_events || 0);
        curr.aiRev += Math.round(Number(row.daily_revenue_inr || 0));
      } else if (row.traffic_type === "Hostile_Scraper") {
        curr.scraper += Number(row.cohort_events || 0);
      } else {
        curr.human += Number(row.cohort_events || 0);
        curr.humanRev += Math.round(Number(row.daily_revenue_inr || 0));
      }
      byDate.set(key, curr);
    }
    return Array.from(byDate.values()).sort((a, b) => a.date.localeCompare(b.date));
  }, [metrics]);

  const featureContrib = useMemo(() => {
    const imp = diagnostics?.feature_importance || {};
    return [
      { key: "ua_signature_score", label: "UA Signature", val: telemetry.ua_signature_score.toFixed(1), gain: imp.ua_signature_score ?? 0.26 },
      { key: "avg_request_interval_ms", label: "Avg Interval", val: `${telemetry.avg_request_interval_ms} ms`, gain: imp.avg_request_interval_ms ?? 0.19 },
      { key: "p95_request_interval_ms", label: "P95 Interval", val: `${Math.round(telemetry.avg_request_interval_ms * 1.5)} ms`, gain: imp.p95_request_interval_ms ?? 0.18 },
      { key: "requests_per_minute", label: "Req / Min", val: `${telemetry.requests_per_minute}`, gain: imp.requests_per_minute ?? 0.15 },
      { key: "avg_payload_bytes", label: "Payload", val: `${(telemetry.avg_payload_bytes / 1024).toFixed(1)} KB`, gain: imp.avg_payload_bytes ?? 0.12 },
      { key: "endpoint_entropy", label: "Entropy", val: `${telemetry.endpoint_entropy.toFixed(1)} b`, gain: imp.endpoint_entropy ?? 0.07 },
    ].sort((a, b) => b.gain - a.gain);
  }, [diagnostics, telemetry]);

  const scraperShare = scraperBw?.bandwidth_share_pct ?? 0;
  const humanShare = humanBw?.bandwidth_share_pct ?? 0;
  const aiShare = aiBw?.bandwidth_share_pct ?? 0;
  const aiRevShare = aiBw?.revenue_share_pct ?? 0;
  const humanRevShare = humanBw?.revenue_share_pct ?? 0;

  const totalReq = kpis?.total_requests ?? funnelRows.reduce((a, r) => a + Number(r.total_events || 0), 0);
  const totalEgressGb = bwRows.reduce((a, r) => a + Number(r.egress_gb || 0), 0);
  const scraperFunnel = funnelRows.find((r) => r.traffic_type === "Hostile_Scraper");
  const humanFunnel = funnelRows.find((r) => r.traffic_type === "Human_Shopper");
  const aiFunnel = funnelRows.find((r) => r.traffic_type === "Friendly_AI_Agent");
  const scraperReqShare = scraperFunnel?.request_share_pct ?? 0;
  const humanReqShare = humanFunnel?.request_share_pct ?? 0;
  const aiReqShare = aiFunnel?.request_share_pct ?? 0;

  // Dynamic proportional ribbon strokes clamped for visual legibility
  const bwStroke = (pct: number) => Math.max(8, Math.min(34, (pct / 100) * 62));
  const revStroke = (pct: number) => Math.max(10, Math.min(34, (pct / 100) * 52));
  const sBwW = bwStroke(scraperShare || 46.8);
  const hBwW = bwStroke(humanShare || 50.6);
  const aBwW = bwStroke(aiShare || 2.6);
  const hRevW = revStroke(humanRevShare || 43.0);
  const aRevW = revStroke(aiRevShare || 57.0);

  return (
    <div className="space-y-14">
      {/* BAND A — Sculptural Asymmetric Editorial Hero (open alabaster canvas, zero boxed card clutter) */}
      <section className="relative overflow-hidden rounded-[28px] bg-gradient-to-br from-white/75 via-alabaster/40 to-mist/70 border border-ink/[0.06] px-7 py-10 sm:px-11 sm:py-12">
        {/* Soft abstract scientific contour geometry */}
        <svg
          viewBox="0 0 560 420"
          className="hero-orb pointer-events-none absolute -right-14 -top-10 h-[420px] w-[520px] opacity-60"
          fill="none"
          aria-hidden="true"
        >
          <circle cx="330" cy="200" r="190" stroke="#B7D8C8" strokeWidth="1" strokeDasharray="4 6" />
          <circle cx="330" cy="200" r="138" stroke="#DCD9F5" strokeWidth="1.5" />
          <circle cx="330" cy="200" r="88" stroke="#477D69" strokeOpacity="0.22" strokeWidth="1" />
          <path d="M 110 340 C 210 210, 310 250, 480 90" stroke="#477D69" strokeOpacity="0.2" strokeWidth="1.2" />
          <circle cx="246" cy="112" r="5" fill="#DCD9F5" />
          <circle cx="430" cy="138" r="4" fill="#B7D8C8" />
          <circle cx="330" cy="200" r="3" fill="#477D69" />
        </svg>

        <div className="relative grid grid-cols-1 gap-10 lg:grid-cols-12 lg:items-end">
          {/* Left Editorial Statement */}
          <div className="lg:col-span-7">
            <div className="inline-flex items-center gap-2 rounded-full border border-sage/20 bg-white/80 px-3.5 py-1 text-[11.5px] font-semibold tracking-wide text-sage shadow-sm">
              <span className="h-1.5 w-1.5 rounded-full bg-sage" />
              Edge Telemetry &amp; Conversion Engine
            </div>
            <h1 className="mt-5 font-display text-[36px] sm:text-[48px] font-bold leading-[1.06] tracking-[-0.035em] text-ink max-w-[16ch]">
              Protect bandwidth. Welcome autonomous buyers.
            </h1>
            <p className="mt-5 max-w-[54ch] text-[15.5px] leading-[1.68] text-muted">
              A single decision layer that stops stealth price scrapers at the edge while routing
              verified AI shopping agents—ChatGPT, Perplexity, and Rufus—straight to structured,
              high-converting product feeds.
            </p>
            <div className="mt-7 flex flex-wrap items-center gap-3">
              <a
                href="#firewall-lab"
                className="inline-flex items-center gap-2 rounded-full bg-sage px-5 py-2.5 text-[13.5px] font-semibold text-white shadow-sm transition hover:bg-sageDeep"
              >
                Open Firewall Lab
                <Zap className="h-3.5 w-3.5" />
              </a>
              <button
                type="button"
                onClick={onJumpStudio}
                className="inline-flex items-center gap-2 rounded-full border border-ink/12 bg-white px-5 py-2.5 text-[13.5px] font-semibold text-ink transition hover:border-sage/40 hover:bg-mist/60"
              >
                Audit a Product SKU
                <ArrowRight className="h-3.5 w-3.5 text-sage" />
              </button>
            </div>
          </div>

          {/* Right Typographic Metric Ledger (hairline rules, zero repetitive boxes) */}
          <div className="lg:col-span-5">
            <div className="divide-y divide-ink/[0.09] border-t border-b border-ink/[0.09] bg-white/60 backdrop-blur-sm rounded-2xl px-6">
              <div className="flex items-baseline justify-between py-4">
                <div>
                  <div className="text-[11.5px] font-medium text-muted">Observed Sessions</div>
                  <div className="font-mono text-[10.5px] text-muted/80">
                    {formatCompact(kpis?.total_requests || 50000)} events · 14d
                  </div>
                </div>
                <div className="font-display text-[26px] font-semibold tracking-[-0.025em] tabular-nums text-ink">
                  {formatCompact(totalSessions || 4797)}
                </div>
              </div>

              <div className="flex items-baseline justify-between py-4">
                <div>
                  <div className="text-[11.5px] font-medium text-muted">Scraper Egress Wasted</div>
                  <div className="mt-0.5 inline-flex rounded-full bg-sand px-2 py-0.5 text-[10px] font-semibold text-sandInk">
                    {scraperShare.toFixed(1)}% of bandwidth · ₹0 GMV
                  </div>
                </div>
                <div className="font-display text-[26px] font-semibold tracking-[-0.025em] tabular-nums text-sandInk">
                  {(kpis?.scraper_wasted_bandwidth_gb ?? 2.74).toFixed(2)}{" "}
                  <span className="text-[14px] font-medium text-muted">GB</span>
                </div>
              </div>

              <div className="flex items-baseline justify-between py-4">
                <div>
                  <div className="text-[11.5px] font-medium text-muted">Friendly AI Agent Revenue</div>
                  <div className="mt-0.5 inline-flex rounded-full bg-lavender/80 px-2 py-0.5 text-[10px] font-semibold text-lavenderInk">
                    {(kpis?.ai_agent_cvr_pct ?? 18.0).toFixed(1)}% CVR · {aiShare.toFixed(1)}% BW
                  </div>
                </div>
                <div className="font-display text-[26px] font-semibold tracking-[-0.025em] tabular-nums text-sage">
                  {formatInrCrores(kpis?.ai_agent_revenue_inr ?? 626547)}
                </div>
              </div>

              <div className="flex items-baseline justify-between py-4">
                <div>
                  <div className="text-[11.5px] font-medium text-muted">Classifier Macro F1</div>
                  <div className="font-mono text-[10.5px] text-muted/80">
                    Stealth recall {((diagnostics?.stealth_scraper_recall ?? 1) * 100).toFixed(0)}% · {((diagnostics?.train_seconds ?? 0.144) * 1000).toFixed(0)}ms train
                  </div>
                </div>
                <div className="font-mono text-[24px] font-semibold tracking-tight tabular-nums text-ink">
                  {(diagnostics?.macro_f1 ?? 1.0).toFixed(4)}
                </div>
              </div>
            </div>
          </div>
        </div>
      </section>

      {/* BAND B — Asymmetric Flow Canvas (Sankey Topology + Open Hairline Live Stream) */}
      <section className="grid grid-cols-1 gap-8 lg:grid-cols-12 items-stretch">
        <BentoCard className="lg:col-span-7 flex flex-col justify-between" padding="p-6 sm:p-8">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <div className="font-mono text-[10.5px] uppercase tracking-[0.14em] text-sage">
                01 / Attribution Topology
              </div>
              <h2 className="mt-1 font-display text-[22px] font-semibold tracking-[-0.025em] text-ink">
                Where egress goes vs. where revenue comes from
              </h2>
            </div>
            <div className="flex flex-wrap items-center gap-3 text-[11px] font-medium text-muted">
              <span className="flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-full bg-[#D9B89C]" />Scrapers</span>
              <span className="flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-full bg-celadon" />Humans</span>
              <span className="flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-full bg-[#ABA4E6]" />AI Agents</span>
              <span className="flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-full bg-sage" />Verified GMV</span>
            </div>
          </div>

          <div className="mt-6">
            <svg viewBox="0 0 760 220" className="w-full h-auto" role="img" aria-label="Bandwidth to revenue flow diagram">
              <defs>
                <linearGradient id="lScraper" x1="0" x2="1" y1="0" y2="0">
                  <stop offset="0%" stopColor="#F2E6D9" stopOpacity="0.95" />
                  <stop offset="100%" stopColor="#E6C9AF" stopOpacity="0.88" />
                </linearGradient>
                <linearGradient id="lHuman" x1="0" x2="1" y1="0" y2="0">
                  <stop offset="0%" stopColor="#B7D8C8" stopOpacity="0.72" />
                  <stop offset="100%" stopColor="#7CB09A" stopOpacity="0.58" />
                </linearGradient>
                <linearGradient id="lAi" x1="0" x2="1" y1="0" y2="0">
                  <stop offset="0%" stopColor="#DCD9F5" stopOpacity="0.98" />
                  <stop offset="100%" stopColor="#477D69" stopOpacity="0.76" />
                </linearGradient>
              </defs>

              {/* Left Source Text (dedicated clear gutter x=0..96, zero ribbon overlap) */}
              <text x="8" y="103" fill="#273B33" fontSize="12" fontFamily="var(--font-mono)" fontWeight="600">
                {totalReq > 0 ? `${(totalReq / 1000).toFixed(1)}k REQ` : "—"}
              </text>
              <text x="8" y="120" fill="#77847B" fontSize="10" fontFamily="var(--font-sans)">
                {totalEgressGb > 0 ? `${totalEgressGb.toFixed(2)} GB egress` : "loading…"}
              </text>
              <rect x="108" y="24" width="12" height="172" rx="6" fill="#273B33" />

              {/* Left -> Middle Ribbons (x=120..286) */}
              <path d="M 120 62 C 185 62, 215 44, 286 44" fill="none" stroke="#F2E6D9" strokeWidth={sBwW} />
              <path d="M 120 112 C 185 112, 215 112, 286 112" fill="none" stroke="#B7D8C8" strokeOpacity="0.62" strokeWidth={hBwW} />
              <path d="M 120 164 C 185 164, 215 178, 286 178" fill="none" stroke="#DCD9F5" strokeWidth={aBwW} />

              {/* Middle Segment Nodes + dedicated label column (x=304..444) */}
              <rect x="286" y="24" width="10" height="40" rx="5" fill="#B46B49" />
              <text x="304" y="40" fill="#273B33" fontSize="11.5" fontFamily="var(--font-sans)" fontWeight="700">Hostile Scrapers</text>
              <text x="304" y="55" fill="#77847B" fontSize="10" fontFamily="var(--font-mono)">
                {scraperShare.toFixed(1)}% BW · {scraperReqShare.toFixed(0)}% req
              </text>

              <rect x="286" y="90" width="10" height="44" rx="5" fill="#7CB09A" />
              <text x="304" y="108" fill="#273B33" fontSize="11.5" fontFamily="var(--font-sans)" fontWeight="700">Human Shoppers</text>
              <text x="304" y="123" fill="#77847B" fontSize="10" fontFamily="var(--font-mono)">
                {humanShare.toFixed(1)}% BW · {humanReqShare.toFixed(0)}% req
              </text>

              <rect x="286" y="160" width="10" height="36" rx="5" fill="#6B61B8" />
              <text x="304" y="175" fill="#273B33" fontSize="11.5" fontFamily="var(--font-sans)" fontWeight="700">Friendly AI Agents</text>
              <text x="304" y="190" fill="#77847B" fontSize="10" fontFamily="var(--font-mono)">
                {aiShare.toFixed(1)}% BW · {aiReqShare.toFixed(0)}% req
              </text>

              {/* Middle -> Outcome Ribbons (start well clear of labels at x=456..608) */}
              <path d="M 456 44 C 516 44, 540 44, 608 44" fill="none" stroke="url(#lScraper)" strokeWidth={sBwW} />
              <path d="M 456 112 C 516 112, 540 128, 608 128" fill="none" stroke="url(#lHuman)" strokeWidth={hRevW} />
              <path d="M 456 178 C 516 178, 540 166, 608 166" fill="none" stroke="url(#lAi)" strokeWidth={aRevW} />

              {/* Right Outcome Nodes + clear right label column (x=626..756) */}
              <rect x="608" y="24" width="10" height="40" rx="5" fill="#B46B49" />
              <text x="626" y="40" fill="#8F5438" fontSize="11.5" fontFamily="var(--font-sans)" fontWeight="700">Wasted Cost</text>
              <text x="626" y="55" fill="#77847B" fontSize="10" fontFamily="var(--font-mono)">₹0.00 revenue</text>

              <rect x="608" y="106" width="10" height="82" rx="5" fill="#477D69" />
              <text x="626" y="132" fill="#477D69" fontSize="11.5" fontFamily="var(--font-sans)" fontWeight="700">Verified GMV</text>
              <text x="626" y="149" fill="#273B33" fontSize="10" fontFamily="var(--font-mono)">AI: {aiRevShare.toFixed(1)}%</text>
              <text x="626" y="165" fill="#77847B" fontSize="10" fontFamily="var(--font-mono)">Human: {humanRevShare.toFixed(1)}%</text>
            </svg>
          </div>
          <p className="mt-4 border-t border-ink/[0.06] pt-4 text-[13px] text-muted leading-relaxed">
            Friendly AI agents generate <span className="font-semibold text-ink">{aiRevShare.toFixed(1)}% of total revenue</span> while consuming just{" "}
            <span className="font-semibold text-ink">{aiShare.toFixed(1)}% of outbound bandwidth</span> — a clear argument for dedicated JSON-LD edge routing.
          </p>
        </BentoCard>

        {/* Open Live Edge Stream — hairline ledger, distinct from white chart frame */}
        <div className="lg:col-span-5 flex flex-col justify-between px-1">
          <div>
            <div className="flex items-center justify-between pb-4 border-b border-ink/[0.09]">
              <div>
                <div className="flex items-center gap-2 font-mono text-[10.5px] uppercase tracking-[0.14em] text-muted">
                  <span className={clsx("h-2 w-2 rounded-full", streamPaused ? "bg-muted/50" : "bg-sage animate-pulse")} />
                  Simulated Ingress Stream
                </div>
                <h2 className="mt-1 font-display text-[20px] font-semibold tracking-[-0.02em] text-ink">
                  Real-time classification
                </h2>
              </div>
              <button
                type="button"
                onClick={() => setStreamPaused((p) => !p)}
                className="inline-flex items-center gap-1.5 rounded-full border border-ink/10 bg-white px-3 py-1.5 text-[11.5px] font-medium text-ink shadow-sm transition hover:border-sage/40"
              >
                {streamPaused ? <Play className="h-3 w-3 text-sage" /> : <Pause className="h-3 w-3 text-muted" />}
                {streamPaused ? "Resume" : "Pause"}
              </button>
            </div>

            <div className="divide-y divide-ink/[0.07]">
              {stream.slice(0, 7).map((ev) => {
                const meta = classMeta(ev.cls);
                return (
                  <div
                    key={ev.id}
                    className="stream-entry flex items-center justify-between gap-3 py-3 transition-colors hover:bg-white/60 px-2 rounded-lg"
                  >
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-2">
                        <span className={clsx("h-2 w-2 shrink-0 rounded-full", meta.dot)} />
                        <span className="truncate text-[13px] font-semibold text-ink">{ev.agent}</span>
                        {ev.spoofed && (
                          <span className="rounded-full bg-sand px-1.5 py-0.5 text-[9.5px] font-semibold text-sandInk">
                            Spoofed
                          </span>
                        )}
                      </div>
                      <div className="mt-0.5 flex items-center gap-2 pl-4 font-mono text-[10.5px] text-muted tabular-nums">
                        <span className="truncate max-w-[175px]">{ev.endpoint}</span>
                        <span>·</span>
                        <span>{ev.intervalMs}ms</span>
                      </div>
                    </div>
                    <div className="flex shrink-0 flex-col items-end gap-0.5">
                      <span
                        className={clsx(
                          "rounded-full border px-2.5 py-0.5 text-[10.5px] font-semibold",
                          meta.bg,
                          meta.text,
                          meta.border
                        )}
                      >
                        {ev.action}
                      </span>
                      <span className="font-mono text-[10px] text-muted tabular-nums">
                        {ev.infMs.toFixed(2)} ms
                      </span>
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        </div>
      </section>

      {/* BAND C — Open 14-Day Cohort Rhythm Chart */}
      <section className="space-y-4">
        <div className="flex flex-wrap items-end justify-between gap-4 border-b border-ink/[0.08] pb-4">
          <div>
            <div className="font-mono text-[10.5px] uppercase tracking-[0.14em] text-muted">
              02 / Temporal Rhythm
            </div>
            <h2 className="mt-1 font-display text-[24px] font-semibold tracking-[-0.025em] text-ink">
              Fourteen-day cohort cadence
            </h2>
          </div>
          <div className="inline-flex rounded-full border border-ink/[0.08] bg-white p-1 shadow-sm">
            {(["events", "revenue"] as const).map((m) => (
              <button
                key={m}
                type="button"
                onClick={() => setChartMode(m)}
                className={clsx(
                  "rounded-full px-4 py-1.5 text-[12px] font-semibold transition",
                  chartMode === m
                    ? "bg-mist text-ink"
                    : "text-muted hover:text-ink"
                )}
              >
                {m === "events" ? "Request Volume" : "Daily Revenue (₹)"}
              </button>
            ))}
          </div>
        </div>

        <BentoCard tone="white" padding="p-6">
          <div className="h-[250px] w-full">
            <ResponsiveContainer width="100%" height="100%">
              <AreaChart data={dailySeries} margin={{ top: 10, right: 12, left: -8, bottom: 0 }}>
                <defs>
                  <linearGradient id="areaHumanLight" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="5%" stopColor="#B7D8C8" stopOpacity={0.65} />
                    <stop offset="95%" stopColor="#B7D8C8" stopOpacity={0.08} />
                  </linearGradient>
                  <linearGradient id="areaScraperLight" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="5%" stopColor="#F2E6D9" stopOpacity={0.9} />
                    <stop offset="95%" stopColor="#F2E6D9" stopOpacity={0.18} />
                  </linearGradient>
                  <linearGradient id="areaAiLight" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="5%" stopColor="#DCD9F5" stopOpacity={0.9} />
                    <stop offset="95%" stopColor="#DCD9F5" stopOpacity={0.16} />
                  </linearGradient>
                </defs>
                <CartesianGrid stroke="#E8ECE7" strokeDasharray="3 3" vertical={false} />
                <XAxis dataKey="date" tick={{ fill: "#77847B", fontSize: 11, fontFamily: "var(--font-mono)" }} axisLine={false} tickLine={false} />
                <YAxis
                  tick={{ fill: "#77847B", fontSize: 11, fontFamily: "var(--font-mono)" }}
                  axisLine={false}
                  tickLine={false}
                  tickFormatter={(v) => (chartMode === "revenue" ? `₹${Math.round(v / 1000)}k` : `${v}`)}
                />
                <Tooltip
                  formatter={(v, name) => [
                    chartMode === "revenue" ? `₹${Number(v).toLocaleString("en-IN")}` : formatCompact(Number(v)),
                    name,
                  ]}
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
                {chartMode === "events" ? (
                  <>
                    <Area type="monotone" dataKey="human" stackId="1" stroke="#477D69" strokeWidth={1.8} fill="url(#areaHumanLight)" name="Human Shoppers" />
                    <Area type="monotone" dataKey="scraper" stackId="1" stroke="#B46B49" strokeWidth={1.6} fill="url(#areaScraperLight)" name="Hostile Scrapers" />
                    <Area type="monotone" dataKey="ai" stackId="1" stroke="#6B61B8" strokeWidth={2} fill="url(#areaAiLight)" name="Friendly AI Agents" />
                  </>
                ) : (
                  <>
                    <Area type="monotone" dataKey="humanRev" stroke="#477D69" strokeWidth={2} fill="url(#areaHumanLight)" name="Human Revenue" />
                    <Area type="monotone" dataKey="aiRev" stroke="#6B61B8" strokeWidth={2.4} fill="url(#areaAiLight)" name="AI Agent Revenue" />
                  </>
                )}
              </AreaChart>
            </ResponsiveContainer>
          </div>
        </BentoCard>
      </section>

      {/* BAND D — Soft Mist Interactive Firewall Lab */}
      <section id="firewall-lab" className="rounded-[28px] bg-mist/75 border border-ink/[0.06] p-6 sm:p-9 space-y-6">
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div>
            <div className="font-mono text-[10.5px] uppercase tracking-[0.14em] text-sage">
              03 / Interactive Decision Lab
            </div>
            <h2 className="mt-1 font-display text-[26px] font-semibold tracking-[-0.025em] text-ink">
              Test the edge firewall live
            </h2>
            <p className="mt-1 text-[14px] text-muted max-w-[56ch]">
              Select a session profile or tune telemetry sliders to query the warm LightGBM model via <code className="font-mono text-[12px] text-ink">POST /predict/session</code>.
            </p>
          </div>
          {prediction && (
            <div className="inline-flex items-center gap-2 rounded-full border border-ink/[0.08] bg-white px-3.5 py-1.5 font-mono text-[11px] text-ink shadow-sm tabular-nums">
              <Zap className="h-3.5 w-3.5 text-sage" />
              <span>inf {prediction.inference_ms.toFixed(2)} ms</span>
              <span className="text-ink/20">|</span>
              <span className="text-muted">wire {(prediction.wire_ms ?? 0).toFixed(2)} ms</span>
            </div>
          )}
        </div>

        {/* 3 Distinct Tonal Preset Selectors */}
        <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
          {FIREWALL_PRESETS.map((preset) => {
            const active = selectedPreset === preset.id;
            const bgActive =
              preset.tone === "warm"
                ? "bg-sand border-sandInk/30 shadow-soft"
                : preset.tone === "lavender"
                ? "bg-lavender/80 border-lavenderInk/30 shadow-soft"
                : "bg-white border-sage/40 shadow-soft";
            const Icon =
              preset.tone === "warm"
                ? ShieldAlert
                : preset.tone === "lavender"
                ? Bot
                : UserCheck;
            const iconColor =
              preset.tone === "warm"
                ? "text-sandInk"
                : preset.tone === "lavender"
                ? "text-lavenderInk"
                : "text-sage";

            return (
              <motion.button
                key={preset.id}
                type="button"
                whileTap={{ scale: 0.99 }}
                onClick={() => {
                  setSelectedPreset(preset.id);
                  setTelemetry(preset.payload);
                }}
                className={clsx(
                  "rounded-2xl border p-5 text-left transition-all",
                  active ? bgActive : "bg-white/65 border-ink/[0.07] hover:bg-white"
                )}
              >
                <div className="flex items-center justify-between gap-2">
                  <Icon className={clsx("h-4 w-4", iconColor)} strokeWidth={2} />
                  <span className="font-mono text-[10px] font-medium text-muted">
                    {preset.badge}
                  </span>
                </div>
                <div className="mt-3 font-display text-[15.5px] font-semibold text-ink">
                  {preset.title}
                </div>
                <p className="mt-1 text-[12.5px] leading-relaxed text-muted">
                  {preset.subtitle}
                </p>
              </motion.button>
            );
          })}
        </div>

        {/* Sliders + Gain Weights + Verdict */}
        <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
          <BentoCard className="lg:col-span-4 space-y-5" padding="p-6">
            <div className="flex items-center justify-between">
              <span className="text-[12px] font-semibold text-ink">Telemetry Signals</span>
              {predicting && <span className="font-mono text-[10.5px] text-sage">updating…</span>}
            </div>
            <div>
              <div className="mb-2 flex justify-between text-[12.5px]">
                <span className="text-muted">Requests / min</span>
                <span className="font-mono font-semibold text-ink tabular-nums">{telemetry.requests_per_minute}</span>
              </div>
              <input
                type="range"
                min={1}
                max={1500}
                step={5}
                value={telemetry.requests_per_minute}
                onChange={(e) => {
                  setSelectedPreset("custom");
                  setTelemetry((t) => ({ ...t, requests_per_minute: Number(e.target.value) }));
                }}
                className="studio-slider slider-warm"
              />
            </div>
            <div>
              <div className="mb-2 flex justify-between text-[12.5px]">
                <span className="text-muted">Avg Interval</span>
                <span className="font-mono font-semibold text-ink tabular-nums">{telemetry.avg_request_interval_ms} ms</span>
              </div>
              <input
                type="range"
                min={15}
                max={15000}
                step={15}
                value={telemetry.avg_request_interval_ms}
                onChange={(e) => {
                  setSelectedPreset("custom");
                  setTelemetry((t) => ({ ...t, avg_request_interval_ms: Number(e.target.value) }));
                }}
                className="studio-slider"
              />
            </div>
            <div>
              <div className="mb-2 flex justify-between text-[12.5px]">
                <span className="text-muted">Structured Specs Ratio</span>
                <span className="font-mono font-semibold text-ink tabular-nums">{Math.round(telemetry.structured_endpoint_ratio * 100)}%</span>
              </div>
              <input
                type="range"
                min={0}
                max={1}
                step={0.05}
                value={telemetry.structured_endpoint_ratio}
                onChange={(e) => {
                  setSelectedPreset("custom");
                  setTelemetry((t) => ({ ...t, structured_endpoint_ratio: Number(e.target.value) }));
                }}
                className="studio-slider slider-lavender"
              />
            </div>
          </BentoCard>

          <BentoCard className="lg:col-span-4 space-y-3" padding="p-6">
            <div className="text-[12px] font-semibold text-ink">Model Gain Weights</div>
            <div className="space-y-3 pt-1">
              {featureContrib.map((f) => (
                <div key={f.key}>
                  <div className="mb-1 flex justify-between text-[11.5px]">
                    <span className="text-ink/85 font-medium">{f.label}</span>
                    <span className="font-mono text-muted tabular-nums">
                      {f.val} · {(f.gain * 100).toFixed(1)}%
                    </span>
                  </div>
                  <div className="h-[6px] w-full rounded-full bg-mist overflow-hidden">
                    <motion.div
                      initial={false}
                      animate={{ width: `${Math.min(100, f.gain * 320)}%` }}
                      transition={{ duration: 0.25 }}
                      className="h-full rounded-full bg-sage"
                    />
                  </div>
                </div>
              ))}
            </div>
          </BentoCard>

          <BentoCard
            tone={
              prediction?.recommended_action === "TARPIT_OR_BLOCK_SCRAPER"
                ? "sand"
                : prediction?.recommended_action === "SERVE_FAST_LLM_JSON_FEED"
                ? "lavender"
                : "white"
            }
            className="lg:col-span-4 flex flex-col justify-between"
            padding="p-6"
          >
            {prediction ? (
              <>
                <div>
                  <div className="text-[11px] font-semibold uppercase tracking-[0.12em] text-muted">
                    Edge Routing Verdict
                  </div>
                  <motion.div
                    key={prediction.recommended_action}
                    initial={{ opacity: 0, y: 4 }}
                    animate={{ opacity: 1, y: 0 }}
                    className="mt-2 font-mono text-[15px] font-bold tracking-tight text-ink"
                  >
                    {prediction.recommended_action}
                  </motion.div>
                  <p className="mt-2.5 text-[13px] leading-relaxed text-ink/80">
                    {prediction.reason}
                  </p>
                </div>

                <div className="mt-5 space-y-2 border-t border-ink/[0.08] pt-4 font-mono text-[11px] tabular-nums">
                  {(["Friendly_AI_Agent", "Human_Shopper", "Hostile_Scraper"] as const).map((cls) => {
                    const p = (prediction.probabilities[cls] || 0) * 100;
                    const meta = classMeta(cls);
                    return (
                      <div key={cls} className="flex items-center gap-2.5">
                        <span className="w-16 text-muted">{meta.short}</span>
                        <div className="h-2 flex-1 rounded-full bg-white/80 overflow-hidden">
                          <motion.div
                            animate={{ width: `${p}%` }}
                            transition={{ duration: 0.2 }}
                            style={{ backgroundColor: meta.color }}
                            className="h-full rounded-full"
                          />
                        </div>
                        <span className="w-12 text-right font-semibold text-ink">{p.toFixed(1)}%</span>
                      </div>
                    );
                  })}
                </div>
              </>
            ) : (
              <div className="flex h-full items-center justify-center text-[13px] text-muted">
                Connecting to classifier…
              </div>
            )}
          </BentoCard>
        </div>
      </section>
    </div>
  );
}
