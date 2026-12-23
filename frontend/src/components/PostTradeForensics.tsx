"use client";

import { AlertTriangle, Microscope } from "lucide-react";
import { useFeed } from "@/lib/useFeed";

interface ForensicsData {
  resolved_directional_count: number;
  closed_paper_count: number;
  excursion_summary: { avg_mfe_pct: number | null; avg_mae_pct: number | null; sample_with_bars: number };
  attribution: {
    avg_raw_return_pct: number | null;
    avg_alpha_return_pct: number | null;
    avg_beta_component_pct: number | null;
    avg_paper_fee_pct: number | null;
  };
  expectancy_matrix: {
    setup: string;
    regime: string;
    count: number;
    win_rate_pct: number;
    expectancy_pct: number;
    mute_recommended: boolean;
  }[];
  excursions: {
    source: string;
    symbol: string;
    action: string;
    return_pct: number;
    mfe_pct: number | null;
    mae_pct: number | null;
  }[];
  status: string;
  note: string;
}

function fmtPct(v: number | null): string {
  if (v === null) return "—";
  return `${v >= 0 ? "+" : ""}${v.toFixed(2)}%`;
}

export function PostTradeForensics() {
  const { data, error } = useFeed<ForensicsData>("/api/forensics");

  return (
    <section className="terminal-panel p-4 space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="flex items-center gap-2">
          <Microscope className="h-4 w-4 text-[#9aa1ac]" aria-hidden="true" />
          <div>
            <h2 className="text-[13px] font-semibold text-[#eceef1]">Post-Trade Forensics (MFE / MAE &amp; Expectancy)</h2>
            <p className="text-[11px] text-[#929ba9]">
              Alpha vs. beta attribution, excursion diagnostics, and Setup × Regime cells flagged for muting.
            </p>
          </div>
        </div>
        {data && (
          <span className="rounded border border-[#23272f] bg-[#0e1014] px-2 py-0.5 text-[10px] font-mono tabular-nums text-[#9aa1ac]">
            {data.status} · {data.resolved_directional_count} ledger / {data.closed_paper_count} paper
          </span>
        )}
      </div>

      {error && <p className="text-xs text-[#f4a4a7]">Forensics unavailable: {error}</p>}

      {data && (
        <>
          <div className="grid grid-cols-2 lg:grid-cols-5 gap-2.5 text-xs">
            {[
              ["Avg Raw Return", fmtPct(data.attribution.avg_raw_return_pct)],
              ["Avg Alpha (β-adj)", fmtPct(data.attribution.avg_alpha_return_pct)],
              ["Avg Beta Drift", fmtPct(data.attribution.avg_beta_component_pct)],
              ["Avg MFE", fmtPct(data.excursion_summary.avg_mfe_pct)],
              ["Avg MAE", fmtPct(data.excursion_summary.avg_mae_pct)],
            ].map(([label, val]) => (
              <div key={label} className="rounded-lg border border-[#23272f] bg-[#0e1014] p-2.5">
                <div className="text-[10px] text-[#929ba9]">{label}</div>
                <div className="mt-1 font-mono tabular-nums text-sm text-[#eceef1]">{val}</div>
              </div>
            ))}
          </div>

          {data.expectancy_matrix.length > 0 ? (
            <div className="overflow-x-auto">
              <table className="w-full text-[11.5px] font-mono tabular-nums">
                <thead className="text-[10px] uppercase text-[#929ba9] border-b border-[#1c2027]">
                  <tr>
                    <th className="py-2 text-left">Setup</th>
                    <th className="py-2 text-left">Regime</th>
                    <th className="py-2 text-right">N</th>
                    <th className="py-2 text-right">Win %</th>
                    <th className="py-2 text-right">EV / Trade</th>
                    <th className="py-2 text-right">Status</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#1a1e25]">
                  {data.expectancy_matrix.map((row) => (
                    <tr key={`${row.setup}-${row.regime}`}>
                      <td className="py-2 text-[#eceef1]">{row.setup}</td>
                      <td className="py-2 text-[#9aa1ac]">{row.regime}</td>
                      <td className="py-2 text-right text-[#9aa1ac]">{row.count}</td>
                      <td className="py-2 text-right text-[#eceef1]">{row.win_rate_pct.toFixed(1)}%</td>
                      <td className={`py-2 text-right ${row.expectancy_pct >= 0 ? "text-[#10b981]" : "text-[#e5484d]"}`}>
                        {fmtPct(row.expectancy_pct)}
                      </td>
                      <td className="py-2 text-right">
                        {row.mute_recommended ? (
                          <span className="inline-flex items-center gap-1 rounded border border-[#e5484d]/40 bg-[#e5484d]/10 px-1.5 py-0.5 text-[9.5px] text-[#f4a4a7]">
                            <AlertTriangle className="h-2.5 w-2.5" aria-hidden="true" />
                            MUTE
                          </span>
                        ) : (
                          <span className="text-[10px] text-[#646b78]">OK</span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <div className="rounded-lg border border-dashed border-[#23272f] bg-[#0e1014] p-3 text-[11px] text-[#929ba9]">
              {data.note}
            </div>
          )}
        </>
      )}
    </section>
  );
}
