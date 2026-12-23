"use client";

import { AlertTriangle, ShieldCheck } from "lucide-react";
import { useFeed } from "@/lib/useFeed";

interface XRayData {
  position_count: number;
  gross_notional_inr_equiv: number;
  net_exposure_pct: number;
  factor_betas: {
    market_beta: number;
    brent_beta: number;
    fx_inrusd_beta: number;
    vix_beta: number;
  };
  portfolio_vol_ann_pct: number | null;
  var_95_1d_pct: number | null;
  var_95_1d_inr_equiv: number | null;
  avg_pairwise_corr: number | null;
  crowding_level: string;
  correlation_matrix: {
    symbols: string[];
    matrix: (number | null)[][];
    high_pairs: { a: string; b: string; corr: number }[];
  };
  warnings: string[];
  data_note: string;
}

const FACTOR_LABELS: [keyof XRayData["factor_betas"], string, number][] = [
  ["market_beta", "Market β (SPY/NIFTY)", 1.5],
  ["brent_beta", "Brent Crude β", 0.8],
  ["fx_inrusd_beta", "USD/INR FX β", 0.8],
  ["vix_beta", "VIX / Fear β", 0.3],
];

function corrCellColor(val: number | null, isDiag: boolean): string {
  if (isDiag) return "bg-[#1d222b] text-[#9aa1ac]";
  if (val === null) return "bg-[#0e1014] text-[#646b78]";
  const a = Math.abs(val);
  if (a >= 0.7) return val > 0 ? "bg-[#e5484d]/25 text-[#f4a4a7]" : "bg-[#10b981]/25 text-[#6ee7b7]";
  if (a >= 0.45) return val > 0 ? "bg-[#eab308]/20 text-[#fde047]" : "bg-[#10b981]/15 text-[#86efac]";
  return "bg-[#111317] text-[#9aa1ac]";
}

export function PortfolioXRay() {
  const { data, error } = useFeed<XRayData>("/api/portfolio/xray");

  return (
    <section className="rounded-xl border border-[#23272f] bg-[#111317] p-4 space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h2 className="text-sm font-semibold text-[#eceef1]">Factor X-Ray &amp; Correlation Risk</h2>
          <p className="text-[11px] text-[#929ba9]">
            Hidden macro betas, parametric 1D VaR 95%, and pairwise crowding across open positions.
          </p>
        </div>
        {data && (
          <span
            className={`inline-flex items-center gap-1 rounded border px-2 py-0.5 text-[10.5px] font-mono ${
              data.crowding_level === "HIGH_CROWDING"
                ? "border-[#e5484d]/40 bg-[#e5484d]/10 text-[#f4a4a7]"
                : data.crowding_level === "MODERATE"
                ? "border-[#eab308]/40 bg-[#eab308]/10 text-[#fde047]"
                : "border-[#23272f] bg-[#171a20] text-[#9aa1ac]"
            }`}
          >
            {data.crowding_level === "HIGH_CROWDING" ? (
              <AlertTriangle className="h-3 w-3" aria-hidden="true" />
            ) : (
              <ShieldCheck className="h-3 w-3" aria-hidden="true" />
            )}
            {data.crowding_level.replace(/_/g, " ")}
          </span>
        )}
      </div>

      {error && <p className="text-xs text-[#f4a4a7]">X-Ray unavailable: {error}</p>}

      {data && (
        <>
          <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 text-xs">
            <div className="rounded-lg border border-[#23272f] bg-[#0e1014] p-3">
              <div className="text-[10.5px] text-[#929ba9]">1D VaR (95%)</div>
              <div className="mt-1 text-base font-mono tabular-nums text-[#eceef1]">
                {data.var_95_1d_pct !== null ? `${data.var_95_1d_pct.toFixed(2)}%` : "—"}
              </div>
              <div className="text-[10px] font-mono tabular-nums text-[#646b78]">
                {data.var_95_1d_inr_equiv !== null ? `₹${data.var_95_1d_inr_equiv.toLocaleString("en-IN")} eq.` : "No open book"}
              </div>
            </div>
            <div className="rounded-lg border border-[#23272f] bg-[#0e1014] p-3">
              <div className="text-[10.5px] text-[#929ba9]">Annualized Vol</div>
              <div className="mt-1 text-base font-mono tabular-nums text-[#eceef1]">
                {data.portfolio_vol_ann_pct !== null ? `${data.portfolio_vol_ann_pct.toFixed(1)}%` : "—"}
              </div>
              <div className="text-[10px] font-mono tabular-nums text-[#646b78]">
                Net exp: {data.net_exposure_pct.toFixed(0)}%
              </div>
            </div>
            <div className="rounded-lg border border-[#23272f] bg-[#0e1014] p-3">
              <div className="text-[10.5px] text-[#929ba9]">Avg Pairwise Corr</div>
              <div className="mt-1 text-base font-mono tabular-nums text-[#eceef1]">
                {data.avg_pairwise_corr !== null ? data.avg_pairwise_corr.toFixed(2) : "—"}
              </div>
              <div className="text-[10px] font-mono text-[#646b78]">Flag &gt; 0.65 crowded</div>
            </div>
            <div className="rounded-lg border border-[#23272f] bg-[#0e1014] p-3">
              <div className="text-[10.5px] text-[#929ba9]">Open Holdings</div>
              <div className="mt-1 text-base font-mono tabular-nums text-[#eceef1]">{data.position_count}</div>
              <div className="text-[10px] font-mono tabular-nums text-[#646b78]">
                ₹{data.gross_notional_inr_equiv.toLocaleString("en-IN")} gross
              </div>
            </div>
          </div>

          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <div className="space-y-2.5">
              <div className="text-[11px] font-medium text-[#9aa1ac]">Weighted Macro Factor Betas</div>
              {FACTOR_LABELS.map(([key, label, scale]) => {
                const v = data.factor_betas[key];
                const pct = Math.min(50, (Math.abs(v) / scale) * 50);
                const pos = v >= 0;
                return (
                  <div key={key} className="space-y-1">
                    <div className="flex justify-between text-[11px]">
                      <span className="text-[#9aa1ac]">{label}</span>
                      <span className="font-mono tabular-nums text-[#eceef1]">{v >= 0 ? `+${v.toFixed(2)}` : v.toFixed(2)}</span>
                    </div>
                    <div className="relative h-2 w-full rounded bg-[#0a0b0d] border border-[#23272f] overflow-hidden">
                      <div className="absolute left-1/2 top-0 bottom-0 w-px bg-[#2a2f3a]" />
                      <div
                        className={`absolute top-0 bottom-0 ${pos ? "bg-[#10b981]/75" : "bg-[#e5484d]/75"}`}
                        style={{
                          left: pos ? "50%" : `${50 - pct}%`,
                          width: `${pct}%`,
                        }}
                      />
                    </div>
                  </div>
                );
              })}
            </div>

            <div className="space-y-2">
              <div className="text-[11px] font-medium text-[#9aa1ac]">Pairwise Correlation Matrix (126D)</div>
              {data.correlation_matrix.symbols.length === 0 ? (
                <div className="rounded-lg border border-dashed border-[#23272f] bg-[#0e1014] p-4 text-[11px] text-[#646b78]">
                  {data.data_note}
                </div>
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full border-collapse text-[10.5px] font-mono tabular-nums">
                    <thead>
                      <tr>
                        <th className="p-1 text-left text-[#646b78]" />
                        {data.correlation_matrix.symbols.map((s) => (
                          <th key={s} className="p-1 text-center text-[#9aa1ac] font-normal">
                            {s.replace(".NS", "")}
                          </th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {data.correlation_matrix.symbols.map((rowSym, i) => (
                        <tr key={rowSym}>
                          <td className="p-1 pr-2 text-left text-[#9aa1ac]">{rowSym.replace(".NS", "")}</td>
                          {data.correlation_matrix.matrix[i].map((val, j) => (
                            <td
                              key={`${rowSym}-${j}`}
                              className={`p-1 text-center border border-[#0a0b0d] ${corrCellColor(val, i === j)}`}
                            >
                              {val === null ? "—" : val.toFixed(2)}
                            </td>
                          ))}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          </div>

          {data.warnings.length > 0 && (
            <div className="space-y-1 rounded-lg border border-[#eab308]/30 bg-[#eab308]/5 p-3">
              {data.warnings.map((w) => (
                <p key={w} className="flex items-start gap-1.5 text-[11px] text-[#fde047]">
                  <AlertTriangle className="h-3.5 w-3.5 shrink-0 mt-0.5" aria-hidden="true" />
                  <span>{w}</span>
                </p>
              ))}
            </div>
          )}
          <p className="text-[10px] text-[#646b78]">{data.data_note}</p>
        </>
      )}
    </section>
  );
}
