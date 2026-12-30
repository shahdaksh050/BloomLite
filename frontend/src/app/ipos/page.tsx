"use client";

import { useState } from "react";
import { useFeed } from "@/lib/useFeed";
import { safeExternalUrl } from "@/lib/safeUrl";
import { AlertTriangle, ArrowUpRight } from "lucide-react";
import { type OpenIPO } from "@/lib/api";

export default function IPOsPage() {
  const [includeSme, setIncludeSme] = useState(true);

  const { data: ipos, error } = useFeed<OpenIPO[]>(`/api/ipos?include_sme=${includeSme}`);
  if (!ipos && !error) return <p role="status">Loading…</p>;
  if (error || !ipos) return <p role="alert">{error}</p>;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3 pb-3 border-b border-[#1c2027]">
        <div>
          <h1 className="text-lg font-semibold text-[#eceef1]">IPO Stress Lab</h1>
          <p className="text-xs text-[#9aa1ac]">Live NSE India IPOs (QIB/NII/Retail) &amp; SEC EDGAR S-1 filings (T1) alongside labeled sample offerings scored against sector peers, oil shocks and volatility.</p>
        </div>

        <label className="inline-flex items-center gap-2 rounded-md border border-[#23272f] bg-[#111317] px-3 py-1.5 text-xs text-[#eceef1] cursor-pointer">
          <input type="checkbox" checked={includeSme} onChange={(e) => setIncludeSme(e.target.checked)} className="accent-[#eceef1]" />
          Include SME
        </label>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        {ipos.map((ipo) => {
          const verdictColor: Record<string, string> = {
            FAVORABLE_SETUP: "border-[#10b981]/35 text-[#6ee7b7] bg-[#10b981]/10",
            SELECTIVE_APPLY: "border-[#9aa1ac]/35 text-[#eceef1] bg-[#9aa1ac]/10",
            CAUTIOUS: "border-[#eab308]/35 text-[#fde047] bg-[#eab308]/10",
            AVOID_RISK_OFF: "border-[#e5484d]/35 text-[#fca5a5] bg-[#e5484d]/10",
          };
          return (
            <div key={ipo.ipo_id} className="terminal-panel p-4 space-y-3">
              <div className="flex items-start justify-between gap-3">
                <div>
                  <div className="text-[10.5px] font-mono text-[#929ba9] uppercase">
                    {ipo.freshness_label} · {ipo.market} · {ipo.board} · {ipo.status}
                  </div>
                  <h2 className="text-[15px] font-semibold text-[#eceef1] mt-0.5">{ipo.company_name}</h2>
                  <div className="text-xs text-[#9aa1ac]">{ipo.sector.replace(/_/g, " ")} · {ipo.price_band} · {ipo.issue_size}</div>
                </div>
                <span className={`rounded border px-2 py-0.5 text-[10.5px] font-mono font-medium tabular-nums ${verdictColor[ipo.verdict]}`}>
                  {ipo.verdict.replace(/_/g, " ")} {ipo.conviction}%
                </span>
              </div>

              <p className="text-[12.5px] text-[#9aa1ac] leading-relaxed">{ipo.eli10_note}</p>

              <div className="grid grid-cols-3 gap-3 pt-2 border-t border-[#1c2027] text-xs tabular-nums">
                <div>
                  <div className="text-[10px] uppercase text-[#929ba9]">Event Score</div>
                  <div className={`font-mono font-medium mt-0.5 ${ipo.world_event_headwind >= 0 ? "text-[#10b981]" : "text-[#f87171]"}`}>
                    {ipo.world_event_headwind >= 0 ? "+" : ""}{ipo.world_event_headwind.toFixed(0)}
                  </div>
                </div>
                <div>
                  <div className="text-[10px] uppercase text-[#929ba9]">Sector Peers</div>
                  <div className={`font-mono font-medium mt-0.5 ${ipo.peer_sector_change_pct >= 0 ? "text-[#10b981]" : "text-[#f87171]"}`}>
                    {ipo.peer_sector_change_pct >= 0 ? "+" : ""}{ipo.peer_sector_change_pct.toFixed(2)}%
                  </div>
                </div>
                <div>
                  <div className="text-[10px] uppercase text-[#929ba9]">QIB / Total</div>
                  <div className="font-mono text-[#eceef1] mt-0.5">
                    {ipo.subscription_qib_x ? `${ipo.subscription_qib_x.toFixed(1)}x` : "—"} / {ipo.subscription_total_x ? `${ipo.subscription_total_x.toFixed(1)}x` : "—"}
                  </div>
                </div>
              </div>

              {ipo.unofficial_gmp_pct != null && (
                <div className="rounded border border-[#eab308]/30 bg-[#eab308]/[0.06] px-2.5 py-1.5 text-[11px] flex items-center justify-between gap-2">
                  <span className="inline-flex items-center gap-1.5 text-[#fde047]">
                    <AlertTriangle className="h-3 w-3 shrink-0" /> Quarantined Tier-4 GMP
                  </span>
                  <span className="font-mono text-[#fde047] tabular-nums">+{ipo.unofficial_gmp_pct.toFixed(1)}%</span>
                </div>
              )}

              <div className="flex items-center justify-between text-[11px] text-[#929ba9] tabular-nums">
                <span>{ipo.open_date} → {ipo.close_date} (List {ipo.listing_date})</span>
                <a href={safeExternalUrl(ipo.filing_url)} target="_blank" rel="noopener noreferrer" className="text-[#eceef1] hover:underline inline-flex items-center gap-0.5">
                  Regulator portal <ArrowUpRight className="h-3 w-3" />
                </a>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}
