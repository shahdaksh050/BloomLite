"use client";

import Link from "next/link";
import { useState } from "react";
import { AlertTriangle, ArrowUpRight } from "lucide-react";
import { useFeed } from "@/lib/useFeed";
import { PaperTradeDrawer, type TradeDraft } from "./PaperTradeDrawer";

interface PlaybookData {
  regime: string;
  regime_damp: number;
  vol_target_pct: number;
  weather: string;
  ideas: {
    symbol: string;
    company_name: string;
    market: "IN" | "US";
    sector: string;
    action: string;
    conviction: number;
    price: number;
    stop_price: number | null;
    target_pct_hi: number;
    why: string;
    main_risk: string;
    days_to_next_earnings: number | null;
    signal_id: string;
  }[];
  scanned_count: number;
  scan_as_of_date: string | null;
  position_alerts: { kind: string; severity: string; symbol: string; message: string }[];
  alert_health: Record<string, string>;
}

export function TodaysPlaybook() {
  const { data } = useFeed<PlaybookData>("/api/playbook");
  const [draft, setDraft] = useState<TradeDraft | null>(null);
  if (!data) return null;

  return (
    <section className="terminal-panel overflow-hidden tabular-nums">
      <div className="px-4 py-3 border-b border-[#23272f] flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-[13px] font-semibold text-[#eceef1]">Today&apos;s Playbook</h2>
          <p className="text-[11px] text-[#9aa1ac]">{data.weather}</p>
        </div>
        <div className="flex items-center gap-3 text-[11px]">
          {data.scanned_count > 0 && (
            <span className="font-mono text-[#929ba9]">{data.scanned_count} auto-scanned</span>
          )}
          <Link href="/portfolio" className="text-[#9aa1ac] hover:text-[#eceef1] inline-flex items-center gap-0.5">
            Portfolio &amp; Scanner <ArrowUpRight className="h-3 w-3" aria-hidden="true" />
          </Link>
        </div>
      </div>

      {data.position_alerts.length > 0 && (
        <div className="px-4 py-2 border-b border-[#23272f] bg-[#eab308]/[0.06] flex flex-wrap gap-3 text-xs text-[#fcd34d]">
          {data.position_alerts.map((a, idx) => (
            <span key={`${a.symbol}-${idx}`} className="inline-flex items-center gap-1.5">
              <AlertTriangle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              {a.message}
            </span>
          ))}
        </div>
      )}

      <div className="p-4">
        {data.ideas.length === 0 ? (
          <p className="text-xs text-[#9aa1ac]">
            No verified directional setups meet today&apos;s quality gate. Run the bulk scanner in{" "}
            <Link href="/portfolio" className="underline text-[#eceef1]">Portfolio</Link> to scan more stocks.
          </p>
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
            {data.ideas.slice(0, 3).map((idea) => {
              const stopPx = idea.stop_price ?? Number((idea.price * 0.94).toFixed(2));
              const tgtPx = Number((idea.price * (1 + Math.max(4, idea.target_pct_hi) / 100)).toFixed(2));
              return (
                <div key={idea.signal_id} className="rounded-md border border-[#23272f] bg-[#0e1014] p-3.5 flex flex-col gap-2">
                  <div className="flex items-start justify-between gap-2">
                    <Link href={`/stock/${encodeURIComponent(idea.symbol)}`} className="min-w-0 hover:underline">
                      <div className="text-[13px] font-medium text-[#eceef1] truncate">{idea.company_name}</div>
                      <div className="text-[10.5px] font-mono text-[#929ba9]">
                        {idea.symbol} · {idea.market} · {idea.action.replace(/_/g, " ")} ({idea.conviction}%)
                      </div>
                    </Link>
                    {typeof idea.days_to_next_earnings === "number" && idea.days_to_next_earnings <= 14 && (
                      <span className="rounded border border-[#eab308]/35 bg-[#eab308]/10 px-1.5 py-0.5 text-[9.5px] font-mono text-[#fcd34d] shrink-0">
                        E:{idea.days_to_next_earnings}d
                      </span>
                    )}
                  </div>
                  <p className="text-[11.5px] text-[#9aa1ac] leading-snug line-clamp-2">{idea.why}</p>
                  <div className="flex items-center justify-between pt-2 mt-auto border-t border-[#1c2027]">
                    <span className="text-[10.5px] font-mono text-[#929ba9]">
                      Last {idea.price.toLocaleString()} · Stop {stopPx.toLocaleString()}
                    </span>
                    <button
                      type="button"
                      onClick={() =>
                        setDraft({
                          symbol: idea.symbol,
                          company_name: idea.company_name,
                          market: idea.market,
                          sector: idea.sector,
                          side: idea.action.includes("BEARISH") ? "SHORT" : "LONG",
                          entry_price: idea.price,
                          stop_price: stopPx,
                          target_price: tgtPx,
                          signal_id: idea.signal_id,
                        })
                      }
                      className="rounded border border-[#323844] bg-[#171a20] px-2 py-0.5 text-[10.5px] font-medium text-[#eceef1] hover:bg-[#23272f] cursor-pointer"
                    >
                      Paper Trade
                    </button>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>

      <PaperTradeDrawer draft={draft} onClose={() => setDraft(null)} />
    </section>
  );
}
