"use client";

import { ArrowRight, ShieldAlert, Target } from "lucide-react";

interface TradePlanLadderProps {
  symbol: string;
  currency: string;
  side: "LONG" | "SHORT";
  spot: number;
  entryLow: number | null;
  entryHigh: number | null;
  stopPrice: number | null;
  targetLow?: number | null;
  targetMid?: number | null;
  targetHigh?: number | null;
  netRr?: number | null;
  suggestedPct?: number | null;
  horizonLabel?: string;
  costBps?: number | null;
  indiaCashWarning?: boolean;
  onPaperTrade?: () => void;
  compact?: boolean;
}

const fmt = (n: number | null | undefined) =>
  n != null && Number.isFinite(n)
    ? n.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })
    : "—";

/**
 * Plain-English visual Stop-Loss -> Current -> Profit Target ladder.
 * Designed so non-traders immediately understand downside risk vs upside reward.
 */
export function TradePlanLadder({
  symbol,
  currency,
  side,
  spot,
  entryLow,
  entryHigh,
  stopPrice,
  targetLow,
  targetMid,
  targetHigh,
  netRr,
  suggestedPct,
  horizonLabel,
  costBps,
  indiaCashWarning,
  onPaperTrade,
  compact = false,
}: TradePlanLadderProps) {
  const effectiveTarget = targetMid ?? targetHigh ?? targetLow ?? null;
  const hasLevels = stopPrice != null && effectiveTarget != null && spot > 0;
  const isShort = side === "SHORT";

  const stopPct = stopPrice != null && spot > 0 ? ((stopPrice - spot) / spot) * 100 : null;
  const tgtPct = effectiveTarget != null && spot > 0 ? ((effectiveTarget - spot) / spot) * 100 : null;

  // Position of spot along the bar [0..100]
  let spotPos = 50;
  if (hasLevels) {
    const lo = Math.min(stopPrice, effectiveTarget, spot);
    const hi = Math.max(stopPrice, effectiveTarget, spot);
    const span = Math.max(hi - lo, spot * 0.01);
    spotPos = Math.max(6, Math.min(94, ((spot - lo) / span) * 100));
  }

  return (
    <div className={`rounded-lg border border-[#23272f] bg-[#111317] ${compact ? "p-3.5" : "p-5"} space-y-4 tabular-nums`}>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <h3 className="text-[13.5px] font-semibold text-[#eceef1]">
              {isShort ? "Short / Exit Plan" : "Buy & Safety Plan"} · {symbol}
            </h3>
            {horizonLabel && (
              <span className="rounded border border-[#23272f] bg-[#171a20] px-2 py-0.5 text-[10.5px] font-mono text-[#9aa1ac]">
                {horizonLabel}
              </span>
            )}
          </div>
          <p className="text-[11.5px] text-[#9aa1ac] mt-0.5">
            {indiaCashWarning
              ? "India cash stocks cannot be shorted for delivery — use this as an exit / avoid guide or F&O hedge."
              : "A safety stop limits your loss if the idea is wrong; the target marks a realistic profit zone."}
          </p>
        </div>

        {onPaperTrade && (
          <button
            type="button"
            onClick={onPaperTrade}
            className="inline-flex items-center gap-1.5 rounded-md bg-[#eceef1] hover:bg-white text-[#0a0b0d] px-3.5 py-1.5 text-xs font-semibold transition-colors cursor-pointer shrink-0"
          >
            Paper Trade This Plan <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
          </button>
        )}
      </div>

      {/* Key numbers grid */}
      <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-2.5 text-xs">
        <div className="rounded-md border border-[#e5484d]/30 bg-[#e5484d]/[0.05] px-3 py-2.5">
          <div className="flex items-center gap-1 text-[10px] uppercase tracking-wider text-[#fca5a5]">
            <ShieldAlert className="h-3 w-3" aria-hidden="true" /> Safety Stop-Loss
          </div>
          <div className="font-mono text-[14px] font-semibold text-[#eceef1] mt-1">
            {fmt(stopPrice)} <span className="text-[10px] font-normal text-[#9aa1ac]">{currency}</span>
          </div>
          <div className="font-mono text-[10.5px] text-[#fca5a5] mt-0.5">
            {stopPct != null ? `${stopPct >= 0 ? "+" : ""}${stopPct.toFixed(1)}% · max risk` : "Exit if wrong"}
          </div>
        </div>

        <div className="rounded-md border border-[#23272f] bg-[#0e1014] px-3 py-2.5">
          <div className="text-[10px] uppercase tracking-wider text-[#9aa1ac]">Entry Zone</div>
          <div className="font-mono text-[14px] font-semibold text-[#eceef1] mt-1">
            {entryLow != null && entryHigh != null ? `${fmt(entryLow)} – ${fmt(entryHigh)}` : fmt(spot)}
          </div>
          <div className="text-[10.5px] text-[#929ba9] mt-0.5">Now: {fmt(spot)} {currency}</div>
        </div>

        <div className="rounded-md border border-[#10b981]/30 bg-[#10b981]/[0.05] px-3 py-2.5">
          <div className="flex items-center gap-1 text-[10px] uppercase tracking-wider text-[#6ee7b7]">
            <Target className="h-3 w-3" aria-hidden="true" /> Profit Target
          </div>
          <div className="font-mono text-[14px] font-semibold text-[#eceef1] mt-1">
            {fmt(effectiveTarget)} <span className="text-[10px] font-normal text-[#9aa1ac]">{currency}</span>
          </div>
          <div className="font-mono text-[10.5px] text-[#6ee7b7] mt-0.5">
            {tgtPct != null ? `${tgtPct >= 0 ? "+" : ""}${tgtPct.toFixed(1)}% goal` : "—"}
            {targetLow != null && targetHigh != null && (
              <span className="text-[#929ba9]"> ({fmt(targetLow)}–{fmt(targetHigh)})</span>
            )}
          </div>
        </div>

        <div className="rounded-md border border-[#23272f] bg-[#0e1014] px-3 py-2.5">
          <div className="text-[10px] uppercase tracking-wider text-[#9aa1ac]">Reward vs. Risk</div>
          <div className="font-mono text-[14px] font-semibold text-[#eceef1] mt-1">
            {netRr != null ? `${netRr.toFixed(2)} : 1` : "—"}
          </div>
          <div className="text-[10.5px] text-[#929ba9] mt-0.5">
            {costBps != null ? `After ~${costBps} bps fees` : "Estimated after fees"}
          </div>
        </div>

        <div className="rounded-md border border-[#23272f] bg-[#0e1014] px-3 py-2.5">
          <div className="text-[10px] uppercase tracking-wider text-[#9aa1ac]">Suggested Size</div>
          <div className="font-mono text-[14px] font-semibold text-[#eceef1] mt-1">
            {suggestedPct != null && suggestedPct > 0 ? `${suggestedPct.toFixed(2)}%` : "0% (Wait)"}
          </div>
          <div className="text-[10.5px] text-[#929ba9] mt-0.5">Share of total portfolio</div>
        </div>
      </div>

      {/* Visual Price Ladder Bar */}
      {hasLevels && (
        <div className="space-y-1.5 pt-1">
          <div className="relative h-2.5 w-full rounded-full bg-[#1a1e25] overflow-hidden flex">
            {isShort ? (
              <>
                <div className="h-full bg-[#10b981]/50" style={{ width: `${spotPos}%` }} />
                <div className="h-full bg-[#e5484d]/50" style={{ width: `${100 - spotPos}%` }} />
              </>
            ) : (
              <>
                <div className="h-full bg-[#e5484d]/50" style={{ width: `${spotPos}%` }} />
                <div className="h-full bg-[#10b981]/50" style={{ width: `${100 - spotPos}%` }} />
              </>
            )}
            <div
              className="absolute top-0 bottom-0 w-[3px] -ml-[1.5px] bg-[#eceef1] shadow"
              style={{ left: `${spotPos}%` }}
              title={`Current Price: ${fmt(spot)} ${currency}`}
            />
          </div>
          <div className="flex items-center justify-between text-[10.5px] font-mono text-[#9aa1ac]">
            <span>
              {isShort ? `Target ${fmt(effectiveTarget)}` : `Stop ${fmt(stopPrice)}`}
            </span>
            <span className="text-[#eceef1]">Current {fmt(spot)} {currency}</span>
            <span>
              {isShort ? `Stop ${fmt(stopPrice)}` : `Target ${fmt(effectiveTarget)}`}
            </span>
          </div>
        </div>
      )}
    </div>
  );
}
