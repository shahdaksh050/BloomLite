"use client";

import { useFeed } from "@/lib/useFeed";
import { CheckCircle2, ShieldAlert } from "lucide-react";

interface CalibrationData {
  champion_version: string;
  challenger_version: string;
  resolved_predictions: number;
  pending_predictions: number;
  directional_accuracy_pct: number;
  brier_score: number;
  pinball_loss_avg: number;
  empirical_80_coverage_pct: number;
  signal_win_rate_pct: number;
  challenger_status: string;
  challenger_pairs: number;
  challenger_p_value: number | null;
  challenger_coverage: number | null;
  chain_integrity_ok: boolean;
  source_trust: {
    source_id: string;
    source_tier: string;
    posterior_trust: number;
    confirmed: number;
    retracted: number;
  }[];
  recent_ledger_entries: {
    prediction_id: string;
    symbol: string;
    action: string;
    conviction: number;
    p10_pct: number;
    p90_pct: number;
    row_hash_short: string;
  }[];
}

export default function CalibrationPage() {

  const { data, error } = useFeed<CalibrationData>("/api/calibration");
  if (error) return <p role="alert">{error}</p>;

  if (!data) return <div className="text-xs font-mono text-[#929ba9] py-16 text-center">Loading calibration ledger...</div>;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3 pb-3 border-b border-[#1c2027]">
        <div>
          <h1 className="text-lg font-semibold text-[#eceef1]">Calibration &amp; Audit Ledger</h1>
          <p className="text-xs text-[#9aa1ac]">
            {data.champion_version} · {data.challenger_status} · {data.challenger_pairs} paired outcomes
            {data.challenger_p_value != null && ` · p = ${data.challenger_p_value}`}
            {data.challenger_coverage != null && ` · ${(data.challenger_coverage * 100).toFixed(1)}% coverage`}
          </p>
        </div>

        <span
          className={`inline-flex items-center gap-1.5 rounded border px-2.5 py-1 text-[11px] font-mono ${
            data.chain_integrity_ok
              ? "border-[#10b981]/35 text-[#6ee7b7] bg-[#10b981]/10"
              : "border-[#e5484d]/35 text-[#fca5a5] bg-[#e5484d]/10"
          }`}
        >
          {data.chain_integrity_ok ? <CheckCircle2 className="h-3.5 w-3.5" /> : <ShieldAlert className="h-3.5 w-3.5" />}
          CHAIN {data.chain_integrity_ok ? "INTACT" : "COMPROMISED"}
        </span>
      </div>

      <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3 tabular-nums">
        {[
          ["Resolved", String(data.resolved_predictions)],
          ["Pending", String(data.pending_predictions)],
          ["Accuracy", data.resolved_predictions > 0 ? `${data.directional_accuracy_pct}%` : "—"],
          ["Brier", data.resolved_predictions > 0 ? data.brier_score.toFixed(4) : "—"],
          ["80% Cov", data.resolved_predictions > 0 ? `${data.empirical_80_coverage_pct}%` : "—"],
          ["Win Rate", data.resolved_predictions > 0 ? `${data.signal_win_rate_pct}%` : "—"],
        ].map(([label, val]) => (
          <div key={label} className="terminal-panel px-3.5 py-3">
            <div className="text-[10px] uppercase tracking-wider text-[#929ba9]">{label}</div>
            <div className="text-base font-mono font-semibold text-[#eceef1] mt-1">{val}</div>
          </div>
        ))}
      </div>

      {data.resolved_predictions === 0 && (
        <div className="terminal-panel px-4 py-2.5 text-xs text-[#9aa1ac]">
          Awaiting elapsed prediction horizons ({data.pending_predictions} pending). Accuracy, Brier score, coverage, and win rate appear automatically once outcomes mature.
        </div>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <div className="terminal-panel overflow-hidden">
          <div className="px-4 py-3 border-b border-[#23272f] flex items-center justify-between">
            <h2 className="text-[13px] font-semibold text-[#eceef1]">Bayesian Source Trust</h2>
            <span className="text-[10px] font-mono text-[#929ba9]">alpha / (alpha+beta)</span>
          </div>
          <div className="divide-y divide-[#1a1e25]">
            {data.source_trust.map((st) => (
              <div key={st.source_id} className="px-4 py-2.5 flex items-center justify-between gap-4 text-xs">
                <div>
                  <div className="font-mono text-[#eceef1]">{st.source_id}</div>
                  <div className="text-[10px] text-[#929ba9]">{st.source_tier} · {st.confirmed} ok / {st.retracted} retracted</div>
                </div>
                <div className="flex items-center gap-3">
                  <div className="w-20 h-1.5 rounded-full bg-[#1e222a] overflow-hidden">
                    <div className="h-full bg-[#eceef1]" style={{ width: `${Math.round(st.posterior_trust * 100)}%` }} />
                  </div>
                  <span className="font-mono tabular-nums text-[#eceef1] w-9 text-right">{Math.round(st.posterior_trust * 100)}%</span>
                </div>
              </div>
            ))}
          </div>
        </div>

        <div className="terminal-panel overflow-x-auto">
          <div className="px-4 py-3 border-b border-[#23272f] flex items-center justify-between">
            <h2 className="text-[13px] font-semibold text-[#eceef1]">Recent Immutable Ledger</h2>
            <span className="text-[10px] font-mono text-[#929ba9]">{data.champion_version}</span>
          </div>
          <table className="w-full text-[11.5px] font-mono tabular-nums">
            <thead className="text-[10px] uppercase text-[#929ba9] border-b border-[#1c2027]">
              <tr>
                <th className="px-4 py-2 text-left">Symbol</th>
                <th className="px-2 py-2 text-left">Signal</th>
                <th className="px-2 py-2 text-right">Band</th>
                <th className="px-4 py-2 text-right">Hash</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#1a1e25]">
              {data.recent_ledger_entries.map((r) => (
                <tr key={r.prediction_id}>
                  <td className="px-4 py-2 text-[#eceef1]">{r.symbol}</td>
                  <td className="px-2 py-2 text-[#9aa1ac]">{r.action}</td>
                  <td className="px-2 py-2 text-right text-[#9aa1ac]">{r.p10_pct.toFixed(1)}..{r.p90_pct.toFixed(1)}%</td>
                  <td className="px-4 py-2 text-right text-[#929ba9]">{r.row_hash_short}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
