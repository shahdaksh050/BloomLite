"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useFeed } from "@/lib/useFeed";
import { ArrowLeft } from "lucide-react";
import { Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { type ImpactBand, type MarketQuote, type TradeSignal, type VerifiedEvent } from "@/lib/api";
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

  const { data, error } = useFeed<StockDetail>(`/api/stocks/${encodeURIComponent(symbol)}`);
  if (error) return <p role="alert">{error}</p>;

  if (!data) return <div className="text-xs font-mono text-[#929ba9] py-16 text-center">Loading {symbol}...</div>;

  const chartData = data.series.map((v, i) => ({ bar: i + 1, price: v }));
  const positive = data.quote.change_pct >= 0;

  return (
    <div className="space-y-4">
      <Link href="/" className="inline-flex items-center gap-1.5 text-xs text-[#9aa1ac] hover:text-[#eceef1]">
        <ArrowLeft className="h-3.5 w-3.5" /> Overview
      </Link>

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

      {data.signal && (
        <div className="terminal-panel p-4 space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-[13px] font-semibold text-[#eceef1]">Research Signal</span>
            <SignalPill signal={data.signal} />
          </div>
          {data.signal.action === "INSUFFICIENT_DATA" ? (
            <p className="text-xs text-[#eab308]">{data.signal.key_risks[0]}</p>
          ) : <div className="text-xs font-mono text-[#9aa1ac] tabular-nums">
            Entry {data.signal.entry_zone_low?.toLocaleString()}–{data.signal.entry_zone_high?.toLocaleString()} ·{" "}
            <span className="text-[#f87171]">Stop {data.signal.invalidation_price?.toLocaleString()}</span> ·{" "}
            Band {data.signal.expected_range_pct[0].toFixed(1)}% / {data.signal.expected_range_pct[1].toFixed(1)}%
            {" "}· R:R {data.signal.risk_reward_ratio} · {data.signal.horizon}
          </div>}
          {data.signal.action !== "INSUFFICIENT_DATA" && data.signal.key_drivers.map((driver) => <p key={driver} className="text-xs text-[#9aa1ac]">{driver}</p>)}
          {data.signal.derivatives_playbook && (
            <div className="text-xs text-[#eceef1]">{data.signal.derivatives_playbook}</div>
          )}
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

      <section className="terminal-panel overflow-hidden">
        <div className="px-4 py-3 border-b border-[#23272f]">
          <h2 className="text-[13px] font-semibold text-[#eceef1]">Related Events</h2>
        </div>
        {data.events.length === 0 ? (
          <div className="p-4 text-xs text-[#929ba9]">No active events mapped directly to {symbol}.</div>
        ) : (
          data.events.map((ev) => <LayeredEventCard key={ev.event_id} event={ev} />)
        )}
      </section>
    </div>
  );
}
