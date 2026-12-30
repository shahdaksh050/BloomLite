"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useFeed } from "@/lib/useFeed";
import { ArrowLeft, Check, Copy } from "lucide-react";
import { PaperTradeDrawer, type TradeDraft } from "@/components/PaperTradeDrawer";
import { TradePlanLadder } from "@/components/TradePlanLadder";
import { PricedInCard } from "@/components/PricedInCard";
import { HedgeFinder } from "@/components/ResearchCalendar";
import { useState } from "react";
import { Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { type ImpactBand, type MarketQuote, type TradeSignal, type VerifiedEvent } from "@/lib/api";
import { SignalResearch } from "@/components/SignalResearch";
import { SignalPill, TrustBadge } from "@/components/Badges";
import { LayeredEventCard } from "@/components/LayeredEventCard";

interface StockDetail {
  quote: MarketQuote;
  series: number[];
  signal: TradeSignal | null;
  events: VerifiedEvent[];
  impacts: ImpactBand[];
  peers: string[];
}

export default function StockPage() {
  const params = useParams<{ symbol: string }>();
  const symbol = decodeURIComponent(params.symbol);
  const [copied, setCopied] = useState(false);
  const [draft, setDraft] = useState<TradeDraft | null>(null);

  const { data, error } = useFeed<StockDetail>(`/api/stocks/${encodeURIComponent(symbol)}`);
  if (error) return <p role="alert">{error}</p>;

  if (!data) return <div className="text-xs font-mono text-[#929ba9] py-16 text-center">Loading {symbol}...</div>;

  const chartData = data.series.map((v, i) => ({ bar: i + 1, price: v }));
  const positive = data.quote.change_pct >= 0;

  async function handleCopy() {
    try {
      await navigator.clipboard.writeText(symbol);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      /* ignore clipboard denial */
    }
  }

  const openPaperTrade = () => {
    const px = data.quote.price;
    const isShort = data.signal?.action.includes("BEARISH") ?? false;
    const stopPx = data.signal?.invalidation_price ?? Number((px * (isShort ? 1.06 : 0.94)).toFixed(2));
    const tgtPx = data.signal?.expected_range_pct
      ? Number((px * (1 + (isShort ? data.signal.expected_range_pct[0] : Math.max(4, data.signal.expected_range_pct[1])) / 100)).toFixed(2))
      : Number((px * (isShort ? 0.88 : 1.12)).toFixed(2));
    setDraft({
      symbol: data.quote.symbol,
      company_name: data.quote.name,
      market: data.quote.market === "IN" ? "IN" : "US",
      sector: data.quote.sector,
      side: isShort ? "SHORT" : "LONG",
      entry_price: px,
      stop_price: stopPx,
      target_price: tgtPx,
      signal_id: data.signal?.signal_id ?? null,
    });
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Link href="/" className="inline-flex items-center gap-1.5 text-xs text-[#9aa1ac] hover:text-[#eceef1]">
          <ArrowLeft className="h-3.5 w-3.5" /> Overview
        </Link>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => void handleCopy()}
            className="inline-flex items-center gap-1 rounded-md border border-[#23272f] bg-[#111317] px-2.5 py-1 text-[11px] font-mono text-[#9aa1ac] hover:text-[#eceef1] cursor-pointer"
          >
            {copied ? <Check className="h-3 w-3 text-[#10b981]" aria-hidden="true" /> : <Copy className="h-3 w-3" aria-hidden="true" />}
            {copied ? "Copied" : "Copy"}
          </button>
          <Link
            href={`/analyze?symbol=${encodeURIComponent(symbol)}`}
            className="rounded-md border border-[#10b981]/40 bg-[#10b981]/10 hover:bg-[#10b981]/20 px-2.5 py-1 text-[11px] font-medium text-[#6ee7b7]"
          >
            Master Analysis
          </Link>
          <Link
            href={`/derivatives?symbol=${encodeURIComponent(symbol)}`}
            className="rounded-md border border-[#23272f] bg-[#111317] px-2.5 py-1 text-[11px] text-[#abb2bd] hover:text-[#eceef1]"
          >
            Options chain
          </Link>
          {!data.quote.symbol.startsWith("^") && !data.quote.symbol.endsWith("=F") && !data.quote.symbol.endsWith("=X") && (
            <button
              type="button"
              onClick={openPaperTrade}
              className="rounded-md bg-[#eceef1] hover:bg-white text-[#0a0b0d] px-3 py-1 text-[11px] font-semibold cursor-pointer"
            >
              Paper Trade
            </button>
          )}
        </div>
      </div>

      <div className="flex flex-wrap items-end justify-between gap-4 pb-3 border-b border-[#1c2027]">
        <div>
          <div className="flex flex-wrap items-center gap-2.5">
            <h1 className="text-2xl font-mono font-semibold text-[#eceef1]">{data.quote.symbol}</h1>
            <TrustBadge provenance={data.quote.provenance} />
          </div>
          <p className="text-xs text-[#9aa1ac] mt-0.5">
            {data.quote.name} · {data.quote.market} · {data.quote.sector.replace(/_/g, " ")}
          </p>
        </div>
        <div className="text-right tabular-nums">
          <div className="text-2xl font-mono font-semibold text-[#eceef1]">
            {data.quote.price.toLocaleString()} <span className="text-xs text-[#929ba9]">{data.quote.currency}</span>
          </div>
          <div className={`text-xs font-mono font-medium ${positive ? "text-[#10b981]" : "text-[#f87171]"}`}>
            {positive ? "+" : ""}{data.quote.change_pct.toFixed(2)}% · RVOL {data.quote.rvol.toFixed(1)}x
          </div>
        </div>
      </div>

      {!data.quote.symbol.startsWith("^") && !data.quote.symbol.endsWith("=F") && !data.quote.symbol.endsWith("=X") && (() => {
        const px = data.quote.price;
        const isShort = data.signal?.action.includes("BEARISH") ?? false;
        const stopPx = data.signal?.invalidation_price ?? Number((px * (isShort ? 1.06 : 0.94)).toFixed(2));
        const tgtLow = data.signal?.target_band_low ?? null;
        const tgtHigh = data.signal?.target_band_high ?? null;
        const tgtMid = tgtLow != null && tgtHigh != null
          ? Number(((tgtLow + tgtHigh) / 2).toFixed(2))
          : data.signal?.expected_range_pct
          ? Number((px * (1 + (isShort ? data.signal.expected_range_pct[0] : Math.max(4, data.signal.expected_range_pct[1])) / 100)).toFixed(2))
          : Number((px * (isShort ? 0.88 : 1.12)).toFixed(2));
        return (
          <TradePlanLadder
            symbol={data.quote.symbol}
            currency={data.quote.currency}
            side={isShort ? "SHORT" : "LONG"}
            spot={px}
            entryLow={data.signal?.entry_zone_low ?? Number((px * 0.992).toFixed(2))}
            entryHigh={data.signal?.entry_zone_high ?? Number((px * 1.006).toFixed(2))}
            stopPrice={stopPx}
            targetLow={tgtLow}
            targetMid={tgtMid}
            targetHigh={tgtHigh}
            netRr={data.signal?.risk_reward_ratio ?? null}
            suggestedPct={data.signal?.suggested_position_pct ?? null}
            horizonLabel={data.signal ? `${data.signal.horizon} plan` : "swing estimate"}
            costBps={data.signal?.cost_round_trip_bps ?? null}
            indiaCashWarning={isShort && data.quote.market === "IN"}
            onPaperTrade={openPaperTrade}
          />
        );
      })()}

      {data.signal && (
        <div className="terminal-panel p-4 space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-[13px] font-semibold text-[#eceef1]">Research Signal &amp; Reasoning</span>
            <SignalPill signal={data.signal} />
          </div>
          <SignalResearch signal={data.signal} />
        </div>
      )}

      <div className="terminal-panel p-4">
        <h2 className="text-[13px] font-semibold text-[#eceef1] mb-3">Price Trend</h2>
        <div className="h-60">
          <ResponsiveContainer width="100%" height="100%">
            <AreaChart data={chartData}>
              <CartesianGrid strokeDasharray="3 3" stroke="#1e222a" />
              <XAxis dataKey="bar" tick={{ fill: "#929ba9", fontSize: 10 }} />
              <YAxis domain={["auto", "auto"]} tick={{ fill: "#929ba9", fontSize: 10 }} />
              <Tooltip contentStyle={{ backgroundColor: "#171a20", borderColor: "#2a2f3a", color: "#eceef1", borderRadius: 6 }} />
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
      </div>

      {data.peers.length > 0 && (
        <div className="flex flex-wrap items-center gap-1.5 text-xs">
          <span className="text-[#929ba9] font-mono text-[10.5px] uppercase mr-1">Peers:</span>
          {data.peers.map((p) => (
            <Link key={p} href={`/stock/${encodeURIComponent(p)}`} className="rounded border border-[#23272f] bg-[#111317] px-2 py-0.5 font-mono text-[#eceef1] hover:border-[#404856]">
              {p}
            </Link>
          ))}
        </div>
      )}

      <PricedInCard symbol={symbol} />
      <HedgeFinder symbol={symbol} />

      <section className="terminal-panel overflow-hidden">
        <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-3 border-b border-[#23272f]">
          <h2 className="text-[13px] font-semibold text-[#eceef1]">Related Events</h2>
          <Link prefetch={false} className="text-xs hover:underline" href={`/gods-eye?stock=${encodeURIComponent(symbol)}`}>
            Compare geopolitical exposure →
          </Link>
        </div>
        {data.events.length === 0 ? (
          <div className="p-4 text-xs text-[#929ba9]">No active events mapped directly to {symbol}.</div>
        ) : (
          data.events.map((ev) => <LayeredEventCard key={ev.event_id} event={ev} />)
        )}
      </section>
      <PaperTradeDrawer draft={draft} onClose={() => setDraft(null)} />
    </div>
  );
}
