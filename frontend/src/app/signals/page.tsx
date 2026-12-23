"use client";

import Link from "next/link";
import { useState } from "react";
import { ChevronDown, Search } from "lucide-react";
import { useFeed } from "@/lib/useFeed";
import type { TradeSignal } from "@/lib/api";
import { SignalPill } from "@/components/Badges";
import { PaperTradeDrawer, type TradeDraft } from "@/components/PaperTradeDrawer";
import { SignalResearch, allocation, agreement, eligible } from "@/components/SignalResearch";

const grid = "grid grid-cols-[minmax(0,1fr)_minmax(0,1.45fr)_2rem] sm:grid-cols-[1fr_1.6fr_0.6fr_0.6fr_2rem] lg:grid-cols-[1.3fr_1.6fr_0.45fr_0.6fr_0.7fr_0.65fr_1fr_0.5fr_2rem] items-center gap-2 px-3 md:px-4";
const control = "h-8 rounded-md border border-[#313741] bg-[#111317] px-2 text-xs text-[#eceef1]";

export default function SignalsPage() {
  const [market, setMarket] = useState("ALL");
  const [mode, setMode] = useState("ALL");
  const [search, setSearch] = useState("");
  const [expanded, setExpanded] = useState<string | null>(null);
  const [draft, setDraft] = useState<TradeDraft | null>(null);
  const { data: signals, error } = useFeed<TradeSignal[]>("/api/signals");
  if (error) return <p role="alert">{error}</p>;
  if (!signals) return <p role="status">Loading signals…</p>;

  const term = search.trim().toLowerCase();
  const scope = signals.filter(s => (market === "ALL" || s.market === market)
    && `${s.symbol} ${s.company_name} ${s.sector}`.toLowerCase().includes(term));
  const ready = scope.filter(eligible);
  const filtered = scope.filter(s => mode === "ALL" || (mode === "BLOCKED" ? !eligible(s)
    : eligible(s) && (mode === "READY" || mode === s.horizon)));
  const reset = () => { setMarket("ALL"); setMode("ALL"); setSearch(""); setExpanded(null); };
  return (
    <div className="space-y-4 tabular-nums">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-lg font-semibold text-[#eceef1]">Research Signals</h1>
          <p className="text-xs text-[#aab2bd] mt-1">{ready.length} eligible · {scope.length - ready.length} withheld · Expand a row to review the evidence.</p>
        </div>
        <div className="flex flex-wrap gap-2">
          <label className="relative w-full sm:w-auto">
            <Search className="absolute top-2 left-2.5 size-4 text-[#9aa1ac]" />
            <input aria-label="Search signals" type="search" value={search} onChange={e => setSearch(e.target.value)}
              placeholder="Symbol, company or sector" className={`${control} pl-8 w-full sm:w-56 placeholder:text-[#929ba9]`} />
          </label>
          <select className={control} aria-label="Market" value={market} onChange={e => setMarket(e.target.value)}>
            <option value="ALL">All markets</option><option value="IN">India</option><option value="US">US</option>
          </select>
          <select className={control} aria-label="Forecast filter" value={mode} onChange={e => setMode(e.target.value)}>
            <option value="ALL">All forecasts</option><option value="READY">Eligible</option>
            <option value="21d">21d factors</option><option value="5d">5d catalysts</option>
            <option value="1d">1d momentum</option><option value="BLOCKED">Withheld</option>
          </select>
        </div>
      </div>
      <div className="terminal-panel overflow-hidden">
        <div className={`${grid} py-3 text-right text-[10px] uppercase tracking-wider text-[#a5adb9]`}>
          <span className="text-left">Symbol</span><span className="text-left">Signal</span>
          <span className="hidden lg:block">Term</span><span className="hidden sm:block">Size</span>
          <span className="hidden lg:block">Agreement</span><span className="hidden sm:block">Ref / Stop</span>
          <span className="hidden lg:block">p10 / p90</span><span className="hidden lg:block">Net R:R</span>
        </div>
        {filtered.map(s => {
          const open = expanded === s.symbol;
          const ok = eligible(s);
          return <section key={s.signal_id} className="border-t border-[#23272f]">
            <div className={`${grid} text-right py-2.5 text-xs font-mono ${open ? "bg-[#1b1f26]" : "hover:bg-[#171a20]"}`}>
              <div className="text-left min-w-0">
                <Link href={`/stock/${encodeURIComponent(s.symbol)}`} prefetch={false}
                  className="font-semibold hover:underline break-all text-[#eceef1]">{s.symbol}</Link>
                <div className="text-[11px] text-[#9aa1ac] font-sans truncate">{s.company_name}</div>
                <span className="hidden lg:block text-[#9aa1ac] text-[10px]">{s.sector.replaceAll("_"," ")}</span>
              </div>
              <div className="text-left font-sans"><SignalPill signal={s} />
                {ok && <div className="lg:hidden text-[11px] text-[#aab2bd] mt-1">{s.horizon}<span className="sm:hidden"> · Size {allocation(s)}</span></div>}
              </div>
              <span className="hidden lg:block text-[#aab2bd]">{ok ? s.horizon : "—"}</span>
              <span className="hidden sm:block">{allocation(s)}</span>
              <span className="hidden lg:block">{agreement(s)}</span>
              <span className="hidden sm:block">{s.reference_price.toLocaleString()}
                <span className="block text-[#f87171] text-[11px]">{ok ? s.invalidation_price?.toLocaleString() ?? "—" : "—"}</span>
              </span>
              <span className="hidden lg:block text-[#abb2bd]">{ok ? s.expected_range_pct.map(n => `${n.toFixed(1)}%`).join(" / ") : "—"}</span>
              <span className="hidden lg:block">{ok && s.risk_reward_ratio != null ? `${s.risk_reward_ratio.toFixed(2)}:1` : "—"}</span>
              <button aria-label={`Review ${s.symbol}`} aria-expanded={open} aria-controls={s.signal_id}
                className="flex items-center justify-center size-8 rounded hover:bg-[#2a3039] text-[#c9d0d9]"
                onClick={() => setExpanded(open ? null : s.symbol)}>
                <ChevronDown className={`size-4 transition-transform ${open ? "rotate-180" : ""}`} />
              </button>
            </div>
            <div id={s.signal_id} hidden={!open} className="px-4 py-4 bg-[#0e1014] space-y-3">
              {open && (
                <>
                  {ok && !s.symbol.startsWith("^") && (
                    <div className="flex justify-end">
                      <button
                        type="button"
                        onClick={() => {
                          const isShort = s.action.includes("BEARISH");
                          const px = s.reference_price;
                          const stopPx = s.invalidation_price ?? Number((px * (isShort ? 1.06 : 0.94)).toFixed(2));
                          const tgtPx = Number((px * (1 + (isShort ? s.expected_range_pct[0] : Math.max(4, s.expected_range_pct[1])) / 100)).toFixed(2));
                          setDraft({
                            symbol: s.symbol,
                            company_name: s.company_name,
                            market: s.market === "IN" ? "IN" : "US",
                            sector: s.sector,
                            side: isShort ? "SHORT" : "LONG",
                            entry_price: px,
                            stop_price: stopPx,
                            target_price: tgtPx,
                            signal_id: s.signal_id,
                          });
                        }}
                        className="rounded-md bg-[#eceef1] hover:bg-white text-[#0a0b0d] px-3 py-1 text-[11px] font-semibold cursor-pointer"
                      >
                        Paper Trade {s.symbol}
                      </button>
                    </div>
                  )}
                  <SignalResearch signal={s} />
                </>
              )}
            </div>
          </section>;
        })}
        {!filtered.length && <div className="text-center text-sm p-8 text-[#aab2bd]">No matching signals. <button className="underline" onClick={reset}>Clear filters</button></div>}
      </div>
      <PaperTradeDrawer draft={draft} onClose={() => setDraft(null)} />
    </div>
  );
}
