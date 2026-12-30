"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { FormEvent, Suspense, useEffect, useState } from "react";
import {
  Activity,
  AlertTriangle,
  BarChart3,
  CheckCircle2,
  Clock,
  Compass,
  Globe2,
  Layers,
  Loader2,
  Search,
  ShieldCheck,
  TrendingUp,
  Zap,
} from "lucide-react";
import { Area, AreaChart, ResponsiveContainer, Tooltip, YAxis } from "recharts";
import { apiGet } from "@/lib/api";
import { TradePlanLadder } from "@/components/TradePlanLadder";
import { PaperTradeDrawer, type TradeDraft } from "@/components/PaperTradeDrawer";
import { SupportResistanceChart, type SupportResistanceData } from "@/components/SupportResistanceChart";

interface MasterPillar {
  id: string;
  label: string;
  score: number | null;
  effective_weight_pct: number;
  available: boolean;
  note: string;
}

interface IntradayMetrics {
  available: boolean;
  session_date?: string | null;
  bars_count?: number;
  vwap?: number;
  vwap_dist_pct?: number;
  vwap_state?: string;
  orb_high?: number;
  orb_low?: number;
  orb_state?: string;
  ema_9?: number;
  ema_21?: number;
  ema_bias?: string;
  rsi_14?: number;
  atr_5m_pct?: number;
  session_high?: number;
  session_low?: number;
  session_change_pct?: number;
  intraday_rvol?: number;
  note?: string;
}

interface MasterAnalysis {
  mode: "swing" | "intraday";
  symbol: string;
  company_name: string;
  market: "US" | "IN";
  currency: string;
  sector: string;
  source: string;
  in_core_universe: boolean;
  as_of_utc: string;
  freshness_label: string;
  intraday_gate?: string | null;
  data_status: string;
  price: number;
  prev_close: number;
  change_pct: number;
  rvol: number;
  series: number[];
  support_resistance: SupportResistanceData;
  intraday: IntradayMetrics;
  master: {
    conviction: number;
    score: number;
    action: string;
    plain_action: string;
    verdict: string;
    pillars_available: number;
    pillars_total: number;
    regime: string;
    regime_damp: number;
    pillars: MasterPillar[];
  };
  trade_plan: {
    side: "LONG" | "SHORT";
    eligible: boolean;
    india_cash_warning: boolean;
    horizon_days: number;
    horizon_label: string;
    entry_zone_low: number;
    entry_zone_high: number;
    stop_loss_price: number;
    stop_loss_pct: number;
    target_low: number;
    target_mid: number;
    target_high: number;
    target_mid_pct: number;
    net_rr_ratio: number;
    suggested_position_pct: number;
    cost_round_trip_bps: number;
  };
  checklist: {
    why_agree: string[];
    why_against: string[];
    when_to_reassess: string[];
  };
  arsenal: {
    technicals: Record<string, unknown>;
    fundamentals: Record<string, unknown>;
    xbrl: Record<string, unknown> | null;
    earnings: Record<string, unknown> | null;
    india_delivery_pct: number | null;
    options: Record<string, unknown> | null;
    betas: {
      market_beta: number | null;
      oil_beta: number | null;
      fx_beta: number | null;
      vix_beta: number | null;
    };
    priced_in: Record<string, unknown>;
    related_events: { event_id: string; headline: string; severity: string; region: string; p50_pct: number }[];
  };
  disclaimer: string;
}

const QUICK_PICKS = ["NVDA", "AAPL", "MSFT", "TSLA", "RELIANCE.NS", "TCS.NS", "HDFCBANK.NS", "INFY.NS"];

function actionStyle(action: string): { ring: string; badge: string; text: string } {
  if (action === "STRONG_BULLISH" || action === "BULLISH") {
    return { ring: "#10b981", badge: "bg-[#10b981]/15 border-[#10b981]/40 text-[#6ee7b7]", text: "text-[#10b981]" };
  }
  if (action === "STRONG_BEARISH" || action === "BEARISH") {
    return { ring: "#e5484d", badge: "bg-[#e5484d]/15 border-[#e5484d]/40 text-[#fca5a5]", text: "text-[#f87171]" };
  }
  if (action === "HEDGE_VOL") {
    return { ring: "#eab308", badge: "bg-[#eab308]/15 border-[#eab308]/40 text-[#fde047]", text: "text-[#eab308]" };
  }
  return { ring: "#9aa1ac", badge: "bg-[#171a20] border-[#323844] text-[#eceef1]", text: "text-[#9aa1ac]" };
}

function fmtVal(v: unknown, suffix = ""): string {
  if (typeof v === "number" && Number.isFinite(v)) {
    return `${v.toLocaleString("en-US", { maximumFractionDigits: 2 })}${suffix}`;
  }
  if (typeof v === "string" && v.trim()) return v.replace(/_/g, " ");
  return "—";
}

function AnalyzeContent() {
  const router = useRouter();
  const params = useSearchParams();
  const initial = (params.get("symbol") || "NVDA").toUpperCase();
  const initialMode: "swing" | "intraday" = params.get("mode") === "intraday" ? "intraday" : "swing";

  const [input, setInput] = useState(initial);
  const [activeSymbol, setActiveSymbol] = useState(initial);
  const [mode, setMode] = useState<"swing" | "intraday">(initialMode);
  const [reloadNonce, setReloadNonce] = useState(0);
  const [data, setData] = useState<MasterAnalysis | null>(null);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState("");
  const [draft, setDraft] = useState<TradeDraft | null>(null);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setErr("");
    apiGet<MasterAnalysis>(`/api/master-analysis/${encodeURIComponent(activeSymbol)}?mode=${mode}`)
      .then((res) => {
        if (!cancelled) setData(res);
      })
      .catch((ex) => {
        if (!cancelled) {
          setData(null);
          setErr(ex instanceof Error ? ex.message : `Could not analyze ${activeSymbol}`);
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [activeSymbol, mode, reloadNonce]);

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    const clean = input.trim().toUpperCase();
    if (!clean) return;
    setActiveSymbol(clean);
    router.replace(`/analyze?symbol=${encodeURIComponent(clean)}&mode=${mode}`);
  }

  function pickSymbol(sym: string) {
    setInput(sym);
    setActiveSymbol(sym);
    router.replace(`/analyze?symbol=${encodeURIComponent(sym)}&mode=${mode}`);
  }

  function switchMode(nextMode: "swing" | "intraday") {
    if (nextMode === mode) return;
    setMode(nextMode);
    router.replace(`/analyze?symbol=${encodeURIComponent(activeSymbol)}&mode=${nextMode}`);
  }

  const openPaperTrade = () => {
    if (!data) return;
    setDraft({
      symbol: data.symbol,
      company_name: data.company_name,
      market: data.market,
      sector: data.sector,
      side: data.trade_plan.side,
      entry_price: data.price,
      stop_price: data.trade_plan.stop_loss_price,
      target_price: data.trade_plan.target_mid,
    });
  };

  const st = actionStyle(data?.master.action || "NEUTRAL_WATCH");
  const gaugePct = Math.max(0, Math.min(100, data?.master.conviction ?? 50));
  const circumference = 2 * Math.PI * 46;
  const dashOffset = circumference - (gaugePct / 100) * circumference;
  const sparkData = (data?.series ?? []).map((price, idx) => ({ idx, price }));
  const positive = (data?.change_pct ?? 0) >= 0;

  return (
    <div className="space-y-5 tabular-nums">
      {/* Header + Custom Ticker Search */}
      <section className="terminal-panel p-5 space-y-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h1 className="text-xl font-semibold text-[#eceef1] flex items-center gap-2">
              <Compass className="h-5 w-5 text-[#10b981]" aria-hidden="true" />
              Master Stock Analysis
            </h1>
            <p className="text-xs text-[#9aa1ac] mt-1">
              Type any US or India NSE ticker (add <span className="font-mono text-[#eceef1]">.NS</span> for India). Everything in BloomLite combines into one clear score and a complete Buy / Stop-Loss / Target plan.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-3">
            {/* Master Mode Switch: Intraday vs Swing / Long-Term */}
            <div
              role="group"
              aria-label="Analysis timeframe mode"
              className="inline-flex rounded-lg border border-[#323844] bg-[#0a0b0d] p-1 text-xs"
            >
              <button
                type="button"
                onClick={() => switchMode("intraday")}
                className={`inline-flex items-center gap-1.5 rounded-md px-3.5 py-1.5 font-medium transition-colors cursor-pointer ${
                  mode === "intraday"
                    ? "bg-[#eab308] text-[#0a0b0d] font-semibold"
                    : "text-[#9aa1ac] hover:text-[#eceef1]"
                }`}
              >
                <Zap className="h-3.5 w-3.5" aria-hidden="true" />
                Intraday (5m)
              </button>
              <button
                type="button"
                onClick={() => switchMode("swing")}
                className={`inline-flex items-center gap-1.5 rounded-md px-3.5 py-1.5 font-medium transition-colors cursor-pointer ${
                  mode === "swing"
                    ? "bg-[#eceef1] text-[#0a0b0d] font-semibold"
                    : "text-[#9aa1ac] hover:text-[#eceef1]"
                }`}
              >
                <Clock className="h-3.5 w-3.5" aria-hidden="true" />
                Swing / Long-Term
              </button>
            </div>
            <span className="inline-flex items-center gap-1.5 text-[11px] text-[#9aa1ac]">
              <ShieldCheck className="h-3.5 w-3.5 text-[#10b981]" aria-hidden="true" />
              Research only
            </span>
          </div>
        </div>

        <form onSubmit={handleSubmit} className="flex flex-col sm:flex-row gap-2.5">
          <label className="relative flex-1">
            <Search className="h-4 w-4 absolute left-3 top-3 text-[#646b78]" aria-hidden="true" />
            <input
              type="text"
              value={input}
              onChange={(e) => setInput(e.target.value)}
              placeholder="Enter any ticker — e.g. AAPL, TSLA, PLTR, RELIANCE.NS, TCS.NS, ZOMATO.NS"
              className="w-full h-10 rounded-md border border-[#323844] bg-[#0a0b0d] pl-9 pr-3 text-sm font-mono text-[#eceef1] placeholder:font-sans placeholder:text-[#646b78] focus:outline-none focus:border-[#eceef1]"
            />
          </label>
          <button
            type="submit"
            disabled={loading}
            className="h-10 px-5 rounded-md bg-[#eceef1] hover:bg-white disabled:opacity-50 text-[#0a0b0d] text-xs font-semibold inline-flex items-center justify-center gap-2 transition-colors cursor-pointer shrink-0"
          >
            {loading ? <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" /> : <Search className="h-4 w-4" aria-hidden="true" />}
            Analyze Stock
          </button>
        </form>

        <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
          <span className="text-[#646b78] mr-1">Try:</span>
          {QUICK_PICKS.map((sym) => (
            <button
              key={sym}
              type="button"
              onClick={() => pickSymbol(sym)}
              className={`rounded border px-2 py-0.5 font-mono transition-colors cursor-pointer ${
                activeSymbol === sym
                  ? "border-[#eceef1] bg-[#eceef1] text-[#0a0b0d] font-semibold"
                  : "border-[#23272f] bg-[#0e1014] text-[#9aa1ac] hover:text-[#eceef1] hover:border-[#323844]"
              }`}
            >
              {sym}
            </button>
          ))}
        </div>
      </section>

      {loading && (
        <div className="terminal-panel py-20 flex flex-col items-center justify-center gap-3 text-xs text-[#9aa1ac]">
          <Loader2 className="h-6 w-6 animate-spin text-[#eceef1]" aria-hidden="true" />
          <span>Running full arsenal on <span className="font-mono text-[#eceef1]">{activeSymbol}</span> (trend, financials, earnings, options, macro)…</span>
        </div>
      )}

      {!loading && err && (
        <div role="alert" className="terminal-panel border-[#e5484d]/40 bg-[#e5484d]/[0.06] p-5 flex flex-wrap items-center justify-between gap-3 text-xs text-[#fca5a5]">
          <div className="flex items-start gap-3">
            <AlertTriangle className="h-4 w-4 shrink-0 mt-0.5" aria-hidden="true" />
            <div>
              <p className="font-semibold text-[#eceef1]">Could not analyze {activeSymbol}</p>
              <p className="mt-1">{err}</p>
            </div>
          </div>
          <button
            type="button"
            onClick={() => setReloadNonce((n) => n + 1)}
            className="rounded-md border border-[#e5484d]/40 bg-[#0a0b0d] px-3 py-1.5 text-[11px] font-medium text-[#eceef1] hover:border-[#fca5a5] cursor-pointer"
          >
            Retry
          </button>
        </div>
      )}

      {!loading && data && data.data_status === "STALE" && (
        <div role="status" className="rounded-md border border-[#e5484d]/35 bg-[#e5484d]/[0.07] px-4 py-2.5 flex items-center gap-2 text-xs text-[#fca5a5]">
          <AlertTriangle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          <span><strong>Stale Data Warning:</strong> Latest price bar for {data.symbol} is outdated. Verify with your broker before acting.</span>
        </div>
      )}

      {!loading && data && (
        <>
          {/* Hero Master Conviction Card */}
          <section className="terminal-panel p-5 grid grid-cols-1 lg:grid-cols-[auto_1fr_auto] gap-6 items-center">
            {/* Score Gauge */}
            <div className="relative h-28 w-28 mx-auto lg:mx-0 shrink-0">
              <svg viewBox="0 0 110 110" className="h-full w-full -rotate-90">
                <circle cx="55" cy="55" r="46" fill="none" stroke="#1f242d" strokeWidth="9" />
                <circle
                  cx="55"
                  cy="55"
                  r="46"
                  fill="none"
                  stroke={st.ring}
                  strokeWidth="9"
                  strokeLinecap="round"
                  strokeDasharray={circumference}
                  strokeDashoffset={dashOffset}
                />
              </svg>
              <div className="absolute inset-0 flex flex-col items-center justify-center">
                <span className="text-2xl font-mono font-bold text-[#eceef1]">{data.master.conviction}</span>
                <span className="text-[10px] uppercase tracking-wider text-[#929ba9]">/ 100</span>
              </div>
            </div>

            {/* Plain-English Verdict */}
            <div className="space-y-2.5 min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <h2 className="text-2xl font-mono font-semibold text-[#eceef1]">{data.symbol}</h2>
                <span className={`rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${st.badge}`}>
                  {data.master.plain_action}
                </span>
                <span className="rounded border border-[#23272f] bg-[#171a20] px-2 py-0.5 text-[10.5px] font-mono text-[#9aa1ac]">
                  {data.master.pillars_available}/{data.master.pillars_total} pillars live
                </span>
                <span className="rounded border border-[#23272f] bg-[#0e1014] px-2 py-0.5 text-[10.5px] font-mono text-[#929ba9]">
                  {data.freshness_label}
                </span>
              </div>
              <p className="text-xs text-[#9aa1ac]">
                {data.company_name} · {data.market === "IN" ? "India (NSE)" : "United States"} · {data.sector.replace(/_/g, " ")}
                {!data.in_core_universe && " · Custom ticker (on-demand)"}
              </p>
              <p className="text-[13.5px] leading-relaxed text-[#eceef1] max-w-3xl">
                {data.master.verdict}
              </p>
            </div>

            {/* Live Price + Actions */}
            <div className="flex flex-col items-start lg:items-end gap-2 shrink-0">
              <div className="text-2xl font-mono font-semibold text-[#eceef1]">
                {data.price.toLocaleString("en-US", { maximumFractionDigits: 2 })}{" "}
                <span className="text-xs font-normal text-[#929ba9]">{data.currency}</span>
              </div>
              <div className={`text-xs font-mono font-medium ${positive ? "text-[#10b981]" : "text-[#f87171]"}`}>
                {positive ? "+" : ""}{data.change_pct.toFixed(2)}% today · Volume {data.rvol.toFixed(1)}× avg
              </div>
              <div className="flex flex-wrap gap-2 pt-1">
                {data.in_core_universe && (
                  <Link
                    href={`/stock/${encodeURIComponent(data.symbol)}`}
                    className="rounded-md border border-[#23272f] bg-[#171a20] hover:border-[#404856] px-3 py-1.5 text-[11px] text-[#eceef1]"
                  >
                    Full Stock Page
                  </Link>
                )}
                <Link
                  href={`/derivatives?symbol=${encodeURIComponent(data.symbol)}`}
                  className="rounded-md border border-[#23272f] bg-[#171a20] hover:border-[#404856] px-3 py-1.5 text-[11px] text-[#eceef1]"
                >
                  Options Chain
                </Link>
              </div>
            </div>
          </section>

          {/* Complete Visual Trade Plan (Stop-Loss, Entry Zone, Profit Target, R:R, Size) */}
          {mode === "intraday" && (
            <div className="rounded-md border border-[#eab308]/35 bg-[#eab308]/[0.06] px-4 py-2.5 flex items-center gap-2 text-xs text-[#fde047]">
              <AlertTriangle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span>
                <strong>Intraday Mode:</strong> Score and stops switch to 5-minute VWAP, Opening Range Breakout, and ATR levels. Public 5m data may be delayed — double-check your broker quote before placing same-day trades.
              </span>
            </div>
          )}

          <TradePlanLadder
            symbol={data.symbol}
            currency={data.currency}
            side={data.trade_plan.side}
            spot={data.price}
            entryLow={data.trade_plan.entry_zone_low}
            entryHigh={data.trade_plan.entry_zone_high}
            stopPrice={data.trade_plan.stop_loss_price}
            targetLow={data.trade_plan.target_low}
            targetMid={data.trade_plan.target_mid}
            targetHigh={data.trade_plan.target_high}
            netRr={data.trade_plan.net_rr_ratio}
            suggestedPct={data.trade_plan.suggested_position_pct}
            horizonLabel={data.trade_plan.horizon_label}
            costBps={data.trade_plan.cost_round_trip_bps}
            indiaCashWarning={data.trade_plan.india_cash_warning}
            onPaperTrade={openPaperTrade}
          />

          {/* Interactive Support & Resistance Chart (Adapts to Intraday 5m vs Daily 90D) */}
          <SupportResistanceChart
            symbol={data.symbol}
            currency={data.currency}
            mode={mode}
            spot={data.price}
            sr={data.support_resistance}
            stopPrice={data.trade_plan.stop_loss_price}
            targetPrice={data.trade_plan.target_mid}
          />

          {/* Intraday Pulse Card (shown when in Intraday mode) */}
          {mode === "intraday" && data.intraday?.available && (
            <section className="terminal-panel p-5 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h2 className="text-[13.5px] font-semibold text-[#eceef1] flex items-center gap-2">
                  <Zap className="h-4 w-4 text-[#eab308]" aria-hidden="true" />
                  Intraday Pulse ({data.intraday.session_date || "Latest session"} · {data.intraday.bars_count} 5-min bars)
                </h2>
                <span className="text-[11px] font-mono text-[#9aa1ac]">
                  Session Range: {fmtVal(data.intraday.session_low)} – {fmtVal(data.intraday.session_high)} {data.currency}
                </span>
              </div>
              <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2.5 text-xs">
                {[
                  ["Session VWAP", fmtVal(data.intraday.vwap), `${data.intraday.vwap_state === "ABOVE_VWAP" ? "Above" : "Below"} (${fmtVal(data.intraday.vwap_dist_pct, "%")})`],
                  ["Opening Range (30m)", `${fmtVal(data.intraday.orb_low)}–${fmtVal(data.intraday.orb_high)}`, fmtVal(data.intraday.orb_state)],
                  ["EMA 9 vs 21", `${fmtVal(data.intraday.ema_9)} / ${fmtVal(data.intraday.ema_21)}`, fmtVal(data.intraday.ema_bias)],
                  ["Intraday RSI-14", fmtVal(data.intraday.rsi_14), Number(data.intraday.rsi_14) >= 70 ? "Overbought" : Number(data.intraday.rsi_14) <= 30 ? "Oversold" : "Balanced"],
                  ["5-min Swing (ATR%)", fmtVal(data.intraday.atr_5m_pct, "%"), "Typical 5m move"],
                  ["Intraday Vol Ratio", fmtVal(data.intraday.intraday_rvol, "×"), "Latest vs median bar"],
                ].map(([title, value, sub]) => (
                  <div key={title} className="rounded-md border border-[#1c2027] bg-[#0e1014] px-3 py-2">
                    <div className="text-[10px] uppercase text-[#929ba9]">{title}</div>
                    <div className="font-mono font-semibold text-[#eceef1] mt-0.5">{value}</div>
                    <div className="text-[10px] text-[#9aa1ac] mt-0.5">{sub}</div>
                  </div>
                ))}
              </div>
            </section>
          )}

          {/* Transparent Master Conviction Breakdown */}
          <section className="terminal-panel p-5 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-[13.5px] font-semibold text-[#eceef1] flex items-center gap-2">
                <Layers className="h-4 w-4 text-[#9aa1ac]" aria-hidden="true" />
                How We Calculated the {data.master.conviction}/100 Score
              </h2>
              <span className="text-[11px] text-[#929ba9]">
                50 = Neutral · Missing signals are excluded (never guessed) · Regime: <span className="font-mono text-[#eceef1]">{data.master.regime}</span>
              </span>
            </div>
            <div className="grid grid-cols-1 md:grid-cols-5 gap-3">
              {data.master.pillars.map((p) => {
                const color =
                  p.score == null
                    ? "#323844"
                    : p.score >= 60
                    ? "#10b981"
                    : p.score <= 42
                    ? "#e5484d"
                    : "#eab308";
                return (
                  <div key={p.id} className="rounded-md border border-[#1c2027] bg-[#0e1014] p-3 space-y-2">
                    <div className="flex items-start justify-between gap-1">
                      <span className="text-[11.5px] font-medium text-[#eceef1] leading-snug">{p.label}</span>
                      <span className="font-mono text-xs font-semibold text-[#eceef1] shrink-0">
                        {p.score != null ? `${Math.round(p.score)}` : "N/A"}
                      </span>
                    </div>
                    <div className="h-1.5 rounded-full bg-[#1a1e25] overflow-hidden">
                      <div className="h-full rounded-full" style={{ width: `${p.score ?? 0}%`, backgroundColor: color }} />
                    </div>
                    <div className="text-[10px] font-mono text-[#646b78]">
                      Weight: {p.available ? `${p.effective_weight_pct}%` : "Excluded"}
                    </div>
                    <p className="text-[11px] leading-snug text-[#9aa1ac]">{p.note}</p>
                  </div>
                );
              })}
            </div>
          </section>

          {/* Plain-English Checklist: Why Agree / Countercase / When to Reassess */}
          <section className="grid grid-cols-1 md:grid-cols-3 gap-4">
            <div className="terminal-panel p-4 space-y-2">
              <h3 className="text-[12.5px] font-semibold text-[#6ee7b7] flex items-center gap-1.5">
                <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" /> Reasons Supporting This View
              </h3>
              <ul className="space-y-1.5 text-xs text-[#abb2bd] list-disc pl-4 leading-relaxed">
                {data.checklist.why_agree.map((t) => <li key={t}>{t}</li>)}
              </ul>
            </div>
            <div className="terminal-panel p-4 space-y-2">
              <h3 className="text-[12.5px] font-semibold text-[#fca5a5] flex items-center gap-1.5">
                <AlertTriangle className="h-3.5 w-3.5" aria-hidden="true" /> What Could Go Wrong
              </h3>
              <ul className="space-y-1.5 text-xs text-[#abb2bd] list-disc pl-4 leading-relaxed">
                {data.checklist.why_against.map((t) => <li key={t}>{t}</li>)}
              </ul>
            </div>
            <div className="terminal-panel p-4 space-y-2">
              <h3 className="text-[12.5px] font-semibold text-[#fde047] flex items-center gap-1.5">
                <Activity className="h-3.5 w-3.5" aria-hidden="true" /> When to Re-Check
              </h3>
              <ul className="space-y-1.5 text-xs text-[#abb2bd] list-disc pl-4 leading-relaxed">
                {data.checklist.when_to_reassess.map((t) => <li key={t}>{t}</li>)}
              </ul>
            </div>
          </section>

          {/* Full Arsenal Breakdown Grid */}
          <section className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            {/* 1. Trend & Momentum */}
            <div className="terminal-panel p-4 space-y-3">
              <div className="flex items-center justify-between">
                <h3 className="text-[13px] font-semibold text-[#eceef1] flex items-center gap-1.5">
                  <TrendingUp className="h-4 w-4 text-[#9aa1ac]" aria-hidden="true" /> Trend &amp; Price Action
                </h3>
                <span className="font-mono text-[11px] text-[#9aa1ac]">
                  {fmtVal(data.arsenal.technicals.technical_rating)}
                </span>
              </div>
              {sparkData.length > 1 && (
                <div className="h-28">
                  <ResponsiveContainer width="100%" height="100%">
                    <AreaChart data={sparkData}>
                      <YAxis domain={["auto", "auto"]} hide />
                      <Tooltip contentStyle={{ backgroundColor: "#171a20", borderColor: "#2a2f3a", color: "#eceef1", fontSize: 11 }} />
                      <Area
                        isAnimationActive={false}
                        type="monotone"
                        dataKey="price"
                        stroke={positive ? "#10b981" : "#e5484d"}
                        fill={positive ? "rgba(16,185,129,0.12)" : "rgba(229,72,77,0.12)"}
                        strokeWidth={1.6}
                      />
                    </AreaChart>
                  </ResponsiveContainer>
                </div>
              )}
              <div className="grid grid-cols-2 sm:grid-cols-3 gap-2 text-xs">
                {[
                  ["Trend Alignment", fmtVal(data.arsenal.technicals.ema_stack)],
                  ["RSI (14D)", fmtVal(data.arsenal.technicals.rsi_14)],
                  ["Trend Strength (ADX)", fmtVal(data.arsenal.technicals.adx_14)],
                  ["12-1M Momentum", fmtVal(data.arsenal.technicals.mom_12_1_pct, "%")],
                  ["Minervini Score", data.arsenal.technicals.minervini_score != null ? `${data.arsenal.technicals.minervini_score}/8` : "—"],
                  ["Volatility (EWMA)", fmtVal(data.arsenal.technicals.ewma_vol_ann_pct, "%")],
                ].map(([k, v]) => (
                  <div key={k} className="rounded border border-[#1c2027] bg-[#0e1014] px-2.5 py-2">
                    <div className="text-[10px] text-[#929ba9]">{k}</div>
                    <div className="font-mono text-[#eceef1] font-medium mt-0.5">{v}</div>
                  </div>
                ))}
              </div>
            </div>

            {/* 2. Business Health & Value */}
            <div className="terminal-panel p-4 space-y-3">
              <div className="flex items-center justify-between">
                <h3 className="text-[13px] font-semibold text-[#eceef1] flex items-center gap-1.5">
                  <BarChart3 className="h-4 w-4 text-[#9aa1ac]" aria-hidden="true" /> Business Health &amp; Valuation
                </h3>
                <span className="font-mono text-[11px] text-[#9aa1ac]">
                  Quality {fmtVal(data.arsenal.fundamentals.quality_score)}/100
                </span>
              </div>
              <div className="grid grid-cols-2 sm:grid-cols-3 gap-2 text-xs">
                {[
                  ["Price / Earnings", fmtVal(data.arsenal.fundamentals.pe_ttm, "×")],
                  ["PEG Ratio", fmtVal(data.arsenal.fundamentals.peg)],
                  ["Return on Equity", fmtVal(data.arsenal.fundamentals.roe_pct, "%")],
                  ["Free Cash Yield", fmtVal(data.arsenal.fundamentals.fcf_yield_pct, "%")],
                  ["Debt / Equity", fmtVal(data.arsenal.fundamentals.debt_to_equity)],
                  ["Piotroski Health", data.arsenal.xbrl?.piotroski_xbrl_score != null ? `${data.arsenal.xbrl.piotroski_xbrl_score}/${data.arsenal.xbrl.piotroski_xbrl_checks} (SEC)` : fmtVal(data.arsenal.fundamentals.piotroski_score, "/9")],
                ].map(([k, v]) => (
                  <div key={k} className="rounded border border-[#1c2027] bg-[#0e1014] px-2.5 py-2">
                    <div className="text-[10px] text-[#929ba9]">{k}</div>
                    <div className="font-mono text-[#eceef1] font-medium mt-0.5">{v}</div>
                  </div>
                ))}
              </div>
              {data.arsenal.xbrl && (
                <div className="text-[11px] text-[#9aa1ac] font-mono">
                  Audited SEC XBRL (FY{String(data.arsenal.xbrl.xbrl_fy)}): Gross Prof/Assets {fmtVal(data.arsenal.xbrl.novy_marx_gross_prof_pct, "%")} · Accruals {fmtVal(data.arsenal.xbrl.accrual_ratio_pct, "%")}
                </div>
              )}
              {Array.isArray(data.arsenal.fundamentals.pros) && data.arsenal.fundamentals.pros.length > 0 && (
                <p className="text-[11.5px] text-[#6ee7b7] leading-snug">
                  Strengths: {(data.arsenal.fundamentals.pros as string[]).slice(0, 2).join(" · ")}
                </p>
              )}
            </div>

            {/* 3. Earnings, Smart Money & Options */}
            <div className="terminal-panel p-4 space-y-3">
              <h3 className="text-[13px] font-semibold text-[#eceef1] flex items-center gap-1.5">
                <Activity className="h-4 w-4 text-[#9aa1ac]" aria-hidden="true" /> Earnings, Smart Money &amp; Options
              </h3>
              <div className="grid grid-cols-2 sm:grid-cols-3 gap-2 text-xs">
                {[
                  ["Last EPS Surprise", fmtVal(data.arsenal.earnings?.eps_surprise_pct, "%")],
                  ["SUE Score", fmtVal(data.arsenal.earnings?.sue_score)],
                  ["Next Earnings", data.arsenal.earnings?.days_to_next_earnings != null ? `${data.arsenal.earnings.days_to_next_earnings}d away` : "—"],
                  ["Options PCR (OI)", fmtVal(data.arsenal.options?.pcr_oi)],
                  ["ATM Implied Vol", fmtVal(data.arsenal.options?.atm_iv_pct, "%")],
                  ["Gamma Flip", fmtVal(data.arsenal.options?.gamma_flip)],
                  ...(data.market === "IN" ? [["NSE Delivery %", fmtVal(data.arsenal.india_delivery_pct, "%")]] : []),
                ].map(([k, v]) => (
                  <div key={k} className="rounded border border-[#1c2027] bg-[#0e1014] px-2.5 py-2">
                    <div className="text-[10px] text-[#929ba9]">{k}</div>
                    <div className="font-mono text-[#eceef1] font-medium mt-0.5">{v}</div>
                  </div>
                ))}
              </div>
              {data.arsenal.options ? (
                <p className="text-[11px] text-[#9aa1ac]">
                  Live options source: <span className="font-mono text-[#eceef1]">{String(data.arsenal.options.chain_source)}</span> · Call wall {fmtVal(data.arsenal.options.call_wall)} · Put wall {fmtVal(data.arsenal.options.put_wall)}
                </p>
              ) : (
                <p className="text-[11px] text-[#929ba9]">No live option chain available right now — options pillar excluded from score.</p>
              )}
            </div>

            {/* 4. Macro, Risk & Geopolitics */}
            <div className="terminal-panel p-4 space-y-3">
              <h3 className="text-[13px] font-semibold text-[#eceef1] flex items-center gap-1.5">
                <Globe2 className="h-4 w-4 text-[#9aa1ac]" aria-hidden="true" /> Macro Sensitivity &amp; World News
              </h3>
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-xs">
                {[
                  ["Market β", fmtVal(data.arsenal.betas.market_beta)],
                  ["Brent Oil β", fmtVal(data.arsenal.betas.oil_beta)],
                  ["USD/INR β", fmtVal(data.arsenal.betas.fx_beta)],
                  ["Priced-In?", fmtVal(data.arsenal.priced_in.verdict)],
                ].map(([k, v]) => (
                  <div key={k} className="rounded border border-[#1c2027] bg-[#0e1014] px-2.5 py-2">
                    <div className="text-[10px] text-[#929ba9]">{k}</div>
                    <div className="font-mono text-[#eceef1] font-medium mt-0.5 truncate" title={v}>{v}</div>
                  </div>
                ))}
              </div>
              {data.arsenal.related_events.length > 0 ? (
                <ul className="space-y-1.5 text-xs">
                  {data.arsenal.related_events.map((ev) => (
                    <li key={ev.event_id} className="flex items-center justify-between gap-2 border-t border-[#1c2027] pt-1.5">
                      <span className="text-[#abb2bd] truncate">{ev.headline}</span>
                      <span className={`font-mono shrink-0 ${ev.p50_pct >= 0 ? "text-[#10b981]" : "text-[#f87171]"}`}>
                        {ev.p50_pct >= 0 ? "+" : ""}{ev.p50_pct.toFixed(1)}%
                      </span>
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="text-[11px] text-[#929ba9]">
                  No verified geopolitical headlines currently hit {data.symbol}. Beta sensitivity reflects 6-month historical moves.
                </p>
              )}
            </div>
          </section>
        </>
      )}

      <PaperTradeDrawer draft={draft} onClose={() => setDraft(null)} />
    </div>
  );
}

export default function AnalyzePage() {
  return (
    <Suspense fallback={<div className="py-16 text-center text-xs font-mono text-[#929ba9]">Loading Master Analysis…</div>}>
      <AnalyzeContent />
    </Suspense>
  );
}
