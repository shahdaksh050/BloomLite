"use client";

import { Gauge } from "lucide-react";
import { useFeed } from "@/lib/useFeed";

interface PricedInData {
  symbol: string;
  verdict: "ALREADY_PRICED_IN" | "PARTIALLY_PRICED_IN" | "FRESH_CATALYST" | "INSUFFICIENT_DATA";
  reason: string;
  move_10d_zscore?: number;
  pre_event_moves: {
    t_1d_pct?: number | null;
    t_5d_pct?: number | null;
    t_10d_pct?: number | null;
    t_20d_pct?: number | null;
  };
  shock_events_count: number;
  avg_abs_shock_move_pct: number | null;
  avg_post_5d_drift_pct: number | null;
  avg_post_21d_drift_pct: number | null;
  implied_move_pct: number | null;
  implied_vs_realized_ratio: number | null;
  days_to_next_earnings: number | null;
  drift_note: string;
}

function fmtSigned(v: number | null | undefined): string {
  if (v === null || v === undefined) return "—";
  return `${v >= 0 ? "+" : ""}${v.toFixed(2)}%`;
}

export function PricedInCard({ symbol }: { symbol: string }) {
  const { data, error } = useFeed<PricedInData>(`/api/stock/${encodeURIComponent(symbol)}/priced-in`);

  const badgeClass =
    data?.verdict === "ALREADY_PRICED_IN"
      ? "border-[#e5484d]/40 bg-[#e5484d]/10 text-[#f4a4a7]"
      : data?.verdict === "PARTIALLY_PRICED_IN"
      ? "border-[#eab308]/40 bg-[#eab308]/10 text-[#fde047]"
      : data?.verdict === "FRESH_CATALYST"
      ? "border-[#10b981]/40 bg-[#10b981]/10 text-[#6ee7b7]"
      : "border-[#23272f] bg-[#171a20] text-[#9aa1ac]";

  return (
    <section className="terminal-panel p-4 space-y-3">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="flex items-center gap-2">
          <Gauge className="h-4 w-4 text-[#9aa1ac]" aria-hidden="true" />
          <div>
            <h2 className="text-[13px] font-semibold text-[#eceef1]">Already Priced In? Event &amp; Drift Check</h2>
            <p className="text-[11px] text-[#929ba9]">Trailing pre-move stretch vs empirical ≥2.2σ post-shock drift and implied move.</p>
          </div>
        </div>
        {data && (
          <span className={`rounded border px-2 py-0.5 text-[10px] font-mono ${badgeClass}`}>
            {data.verdict.replace(/_/g, " ")}
          </span>
        )}
      </div>

      {error && <p className="text-xs text-[#f4a4a7]">Check unavailable: {error}</p>}

      {data && (
        <>
          <p className="text-xs text-[#eceef1]">{data.reason}</p>
          <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-6 gap-2 text-xs">
            {[
              ["Move 5D", fmtSigned(data.pre_event_moves.t_5d_pct)],
              ["Move 10D", fmtSigned(data.pre_event_moves.t_10d_pct)],
              ["Avg |Shock|", data.avg_abs_shock_move_pct !== null ? `±${data.avg_abs_shock_move_pct.toFixed(2)}%` : "—"],
              ["Post 5D Drift", fmtSigned(data.avg_post_5d_drift_pct)],
              ["Post 21D Drift", fmtSigned(data.avg_post_21d_drift_pct)],
              [
                "Implied Move",
                data.implied_move_pct !== null
                  ? `±${data.implied_move_pct.toFixed(1)}%${data.implied_vs_realized_ratio ? ` (${data.implied_vs_realized_ratio}x)` : ""}`
                  : "—",
              ],
            ].map(([label, val]) => (
              <div key={label} className="rounded border border-[#23272f] bg-[#0e1014] px-2.5 py-2">
                <div className="text-[10px] text-[#929ba9]">{label}</div>
                <div className="mt-0.5 font-mono tabular-nums text-[#eceef1]">{val}</div>
              </div>
            ))}
          </div>
          <p className="text-[10px] font-mono text-[#646b78]">
            {data.drift_note} · Shocks (1Y): {data.shock_events_count}
            {data.days_to_next_earnings !== null ? ` · Next earnings: ${data.days_to_next_earnings}d` : ""}
          </p>
        </>
      )}
    </section>
  );
}
