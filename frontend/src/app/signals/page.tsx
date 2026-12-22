"use client";

import Link from "next/link";
import { useState } from "react";
import { useFeed } from "@/lib/useFeed";
import { type TradeSignal } from "@/lib/api";
import { SignalPill } from "@/components/Badges";

export default function SignalsPage() {
  const [market, setMarket] = useState("ALL");

  const { data: signals, error } = useFeed<TradeSignal[]>("/api/signals");
  if (!signals && !error) return <p role="status">Loading…</p>;
  if (error || !signals) return <p role="alert">{error}</p>;

  const filtered = signals.filter((s) => market === "ALL" || s.market === market);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3 pb-3 border-b border-[#1c2027]">
        <div>
          <h1 className="text-lg font-semibold text-[#eceef1]">Research Signals</h1>
          <p className="text-xs text-[#9aa1ac]">Deterministic bias, conviction, invalidation stop &amp; options playbook. Fail-closed on stale data.</p>
        </div>

        <div className="inline-flex rounded-md border border-[#23272f] bg-[#111317] p-0.5 text-xs">
          {["ALL", "IN", "US", "GLOBAL"].map((m) => (
            <button
              key={m}
              onClick={() => setMarket(m)}
              className={`px-3 py-1 rounded-sm cursor-pointer transition-colors ${
                market === m ? "bg-[#eceef1] text-[#0a0b0d] font-medium" : "text-[#9aa1ac] hover:text-white"
              }`}
            >
              {m}
            </button>
          ))}
        </div>
      </div>

      <div className="terminal-panel overflow-x-auto">
        <table className="w-full text-[12px] tabular-nums">
          <thead className="text-[10.5px] uppercase tracking-wider text-[#929ba9] border-b border-[#23272f]">
            <tr>
              <th className="text-left font-medium px-4 py-2.5">Symbol</th>
              <th className="text-left font-medium px-2 py-2.5 hidden sm:table-cell">Sector</th>
              <th className="text-left font-medium px-2 py-2.5">Signal</th>
              <th className="text-right font-medium px-2 py-2.5">Ref</th>
              <th className="text-right font-medium px-2 py-2.5">Stop</th>
              <th className="text-right font-medium px-2 py-2.5 hidden md:table-cell">p10 / p90</th>
              <th className="text-right font-medium px-4 py-2.5 hidden md:table-cell">R:R</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-[#1a1e25]">
            {filtered.map((s) => (
              <tr key={s.signal_id} className="hover:bg-[#171a20] transition-colors">
                <td className="px-4 py-2.5">
                  <Link href={`/stock/${encodeURIComponent(s.symbol)}`} className="font-mono font-medium text-[#eceef1] hover:underline">
                    {s.symbol}
                  </Link>
                  <div className="text-[11px] text-[#929ba9]">{s.company_name}</div>
                </td>
                <td className="px-2 py-2.5 text-[11px] text-[#9aa1ac] hidden sm:table-cell">{s.sector.replace(/_/g, " ")}</td>
                <td className="px-2 py-2.5"><SignalPill signal={s} /></td>
                <td className="px-2 py-2.5 text-right font-mono text-[#eceef1]">{s.reference_price.toLocaleString()}</td>
                <td className="px-2 py-2.5 text-right font-mono text-[#f87171]">
                  {s.invalidation_price ? s.invalidation_price.toLocaleString() : "—"}
                </td>
                <td className="px-2 py-2.5 text-right font-mono text-[#9aa1ac] hidden md:table-cell">
                  {s.action === "INSUFFICIENT_DATA" ? "—" : `${s.expected_range_pct[0].toFixed(1)}% / ${s.expected_range_pct[1].toFixed(1)}%`}
                </td>
                <td className="px-4 py-2.5 text-right font-mono text-[#eceef1] hidden md:table-cell">
                  {s.risk_reward_ratio ? `${s.risk_reward_ratio}:1` : "—"}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
