"use client";

import { QuantDiagnostics } from "@/components/QuantDiagnostics";
import { PostTradeForensics } from "@/components/PostTradeForensics";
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
  asaci_status: string;
  asaci_alpha_lo: number;
  asaci_alpha_hi: number;
  asaci_miss_lo?: number | null;
  asaci_miss_hi?: number | null;
  directional_samples: number;
  deflated_sharpe_prob: number | null;
  offline_challenger_21d?: {
    status: string;
    scale_lo: number;
    scale_hi: number;
    artifact_sha256_short: string;
    cpcv_mean_ic: number;
  } | null;
  source_trust: {
    source_id: string;
    source_tier: string;
    posterior_trust: number;
    confirmed: number;
    retracted: number;
  }[];
  recent_ledger_entries: {
    prediction_id: string;
    horizon: string;
    sessions_remaining?: number | null;
    resolved?: boolean;
    symbol: string;
    action: string;
    conviction: number;
    p10_pct: number;
    p90_pct: number;
    row_hash_short: string;
  }[];
}

const percent = (value?: number | null) => value == null ? "—" : `${(value * 100).toFixed(1)}%`;

export default function CalibrationPage() {

  const { data, error } = useFeed<CalibrationData>("/api/calibration");
  if (error) return <p role="alert">{error}</p>;

  if (!data) return <div className="text-xs font-mono text-[#929ba9] py-16 text-center">Loading calibration ledger...</div>;

  const offline = data.offline_challenger_21d;
  return (
    <div className="space-y-4 tabular-nums">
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
          ["Win Rate", data.directional_samples > 0 ? `${data.signal_win_rate_pct}%` : "—"],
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

      <div className="terminal-panel grid md:grid-cols-3 divide-y md:divide-y-0 md:divide-x divide-[#23272f] text-xs text-[#abb2bd]">
        <section className="space-y-2 p-4">
          <h2 className="font-semibold text-[13px] text-[#eceef1]">Adaptive coverage · ASACI</h2>
          <div className="font-mono text-[11px]">{data.asaci_status}</div>
          <dl className="grid grid-cols-2 gap-3">
            <div><dt>Lower / upper α</dt>
              <dd className="font-mono text-[#eceef1] mt-1">{percent(data.asaci_alpha_lo)} / {percent(data.asaci_alpha_hi)}</dd></div>
            <div><dt>Observed misses</dt>
              <dd className="font-mono text-[#eceef1] mt-1">{percent(data.asaci_miss_lo)} / {percent(data.asaci_miss_hi)}</dd></div>
          </dl>
          <p className="leading-5">{data.resolved_predictions ? "Each tail targets a 10% miss rate." : "Initial settings. Miss rates need resolved forecasts."}</p>
        </section>
        <section className="space-y-2 p-4">
          <h2 className="font-semibold text-[13px] text-[#eceef1]">Deflated Sharpe probability</h2>
          <p className="font-mono text-lg text-[#eceef1]">{percent(data.deflated_sharpe_prob)}</p>
          <p className="leading-5">{data.directional_samples ?? 0} directional outcomes · {data.deflated_sharpe_prob == null
            ? "Requires at least 10 directional outcomes."
            : "Adjusted for sample size, return distribution and multiple trials."}</p>
        </section>
        <section className="space-y-2 p-4">
          <h2 className="font-semibold text-[13px] text-[#eceef1]">21d factor bands · Offline</h2>
          {offline ? <>
            <p className="font-mono text-[11px]">{offline.status} · {offline.artifact_sha256_short}</p>
            <p className="text-[#eceef1] font-mono">Low ×{offline.scale_lo} · High ×{offline.scale_hi}</p>
            <p>Cross-validation mean IC {offline.cpcv_mean_ic.toFixed(4)}</p>
          </> : <p>Using baseline widths. No qualified offline model loaded.</p>}
          <p className="text-[11px]">Live challenger evaluation runs separately.</p>
        </section>
      </div>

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
          <p className="px-4 py-2 text-[11px] text-[#abb2bd]">
            Counts completed SPY or Nifty sessions. New directional outcomes deduct estimated round-trip costs.
            Forecast accuracy uses gross price returns.
          </p>
          <table className="w-full text-[11.5px] font-mono tabular-nums">
            <thead className="text-[10px] uppercase text-[#929ba9] border-b border-[#1c2027]">
              <tr>
                <th className="px-4 py-2 text-left">Symbol</th>
                <th className="px-2 py-2 text-left">Signal</th>
                <th className="px-2 py-2 text-right">Band</th>
                <th className="px-2 py-2 text-right">Sessions left</th>
                <th className="px-4 py-2 text-right">Hash</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#1a1e25]">
              {data.recent_ledger_entries.map((r) => (
                <tr key={r.prediction_id}>
                  <td className="px-4 py-2 text-[#eceef1]">{r.symbol} <span className="text-[#9aa1ac]">{r.horizon}</span></td>
                  <td className="px-2 py-2 text-[#9aa1ac]">{r.action}</td>
                  <td className="px-2 py-2 text-right text-[#9aa1ac]">{r.p10_pct.toFixed(1)}..{r.p90_pct.toFixed(1)}%</td>
                  <td className="px-2 py-2 text-right">{r.resolved ? "Scored" : r.sessions_remaining ?? "—"}</td>
                  <td className="px-4 py-2 text-right text-[#929ba9]">{r.row_hash_short}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      <PostTradeForensics />
      <QuantDiagnostics />
    </div>
  );
}
