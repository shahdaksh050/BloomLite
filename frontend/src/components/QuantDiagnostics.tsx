"use client";

import { useFeed } from "@/lib/useFeed";
import { Activity, AlertTriangle, CheckCircle2, Gauge } from "lucide-react";

interface RouteRow {
  route: string;
  requests: number;
  errors_5xx: number;
  errors_4xx: number;
  p50_ms: number;
  p95_ms: number;
  p99_ms: number;
  avg_ms: number;
}

interface CircuitRow {
  name: string;
  state: string;
  failures: number;
  total_ok: number;
  total_fail: number;
  last_error: string;
}

interface ObservabilityData {
  uptime_seconds: number;
  red: {
    total_requests: number;
    errors_5xx: number;
    errors_4xx: number;
    error_rate_pct: number;
    p50_ms: number;
    p95_ms: number;
    p99_ms: number;
    routes: RouteRow[];
  };
  refresh: {
    total_cycles: number;
    failed_cycles: number;
    last_duration_ms: number | null;
    avg_duration_ms: number | null;
  };
  runtime: {
    snapshot_age_seconds: number;
    ws_clients: number;
    quotes_verified: number;
    quotes_total: number;
    events_verified: number;
    signals_actionable: number;
    signals_withheld: number;
    daytrading_gate: string;
    circuit_breakers: CircuitRow[];
  };
}

interface DiagnosticsData {
  factors: {
    universe_size: number;
    effective_factors: number | null;
    condition_number: number | null;
    coverage: {
      factor: string;
      observed: number;
      missing: number;
      coverage_pct: number;
      mean: number | null;
      std: number | null;
    }[];
    correlation: {
      labels: string[];
      matrix: (number | null)[][];
      high_pairs: { a: string; b: string; r: number; n: number }[];
    };
    psi_drift: Record<string, { psi: number; status: string }>;
    sector_tilt: { sector: string; count: number; share_pct: number; concentrated: boolean }[];
  };
  calibration: {
    samples: number;
    brier_score: number | null;
    brier_ref: number | null;
    brier_skill_score: number | null;
    bins: { label: string; avg_prob_pct: number; empirical_pct: number; count: number }[];
  };
  ic_decay_profile: { horizon_days: number; mean_ic: number; ic_ir: number; samples: number }[] | null;
}

const corrCellColor = (val: number | null): string => {
  if (val === null) return "bg-[#14171d] text-[#646b78]";
  const a = Math.abs(val);
  if (val >= 0.7) return "bg-[#10b981]/30 text-[#6ee7b7]";
  if (val <= -0.7) return "bg-[#e5484d]/30 text-[#fca5a5]";
  if (val > 0.25) return "bg-[#10b981]/12 text-[#d1fae5]";
  if (val < -0.25) return "bg-[#e5484d]/12 text-[#fee2e2]";
  return a < 0.05 ? "bg-[#14171d] text-[#929ba9]" : "bg-[#171a20] text-[#abb2bd]";
};

const psiTone = (status: string): string => {
  if (status === "SIGNIFICANT_SHIFT") return "text-[#fca5a5] border-[#e5484d]/35 bg-[#e5484d]/10";
  if (status === "MODERATE_SHIFT") return "text-[#fcd34d] border-[#eab308]/35 bg-[#eab308]/10";
  return "text-[#6ee7b7] border-[#10b981]/35 bg-[#10b981]/10";
};

const formatAge = (s: number): string => {
  if (s < 60) return `${Math.round(s)}s`;
  if (s < 3600) return `${Math.floor(s / 60)}m ${Math.round(s % 60)}s`;
  return `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`;
};

export function QuantDiagnostics() {
  const { data: obs, error: obsErr } = useFeed<ObservabilityData>("/api/observability");
  const { data: diag, error: diagErr } = useFeed<DiagnosticsData>("/api/diagnostics");
  const { data: pb } = useFeed<{ alert_health: Record<string, string> }>("/api/playbook");

  return (
    <div className="space-y-4 tabular-nums">
      {/* Row 1: System Observability (RED & Feed Health) */}
      <section className="terminal-panel overflow-hidden">
        <div className="px-4 py-3 border-b border-[#23272f] flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Activity className="h-4 w-4 text-[#9aa1ac]" aria-hidden="true" />
            <h2 className="text-[13px] font-semibold text-[#eceef1]">System Observability · RED &amp; Feed Health</h2>
          </div>
          <span className="text-[10px] font-mono text-[#929ba9]">Prometheus scrape: /metrics</span>
        </div>

        {obsErr && <p role="alert" className="p-4 text-xs text-[#fca5a5]">{obsErr}</p>}
        {!obs && !obsErr && <p className="p-4 text-xs font-mono text-[#929ba9]">Loading telemetry…</p>}
        {obs && (
          <div className="p-4 space-y-4">
            <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2.5">
              {[
                ["Requests", String(obs.red.total_requests)],
                ["5xx Rate", `${obs.red.error_rate_pct.toFixed(2)}%`],
                ["P50 / P95", `${obs.red.p50_ms} / ${obs.red.p95_ms}ms`],
                ["Refresh", obs.refresh.last_duration_ms != null ? `${(obs.refresh.last_duration_ms / 1000).toFixed(1)}s` : "—"],
                ["Feed Age", formatAge(obs.runtime.snapshot_age_seconds)],
                ["WS / Gate", `${obs.runtime.ws_clients} · ${obs.runtime.daytrading_gate}`],
              ].map(([label, val]) => (
                <div key={label} className="rounded border border-[#23272f] bg-[#0e1014] px-3 py-2">
                  <div className="text-[10px] uppercase tracking-wider text-[#929ba9]">{label}</div>
                  <div className="text-xs font-mono font-semibold text-[#eceef1] mt-1">{val}</div>
                </div>
              ))}
            </div>

            <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
              <div className="overflow-x-auto rounded border border-[#23272f]">
                <table className="w-full text-[11px] font-mono">
                  <thead className="bg-[#0e1014] text-[10px] uppercase text-[#929ba9] border-b border-[#1c2027]">
                    <tr>
                      <th className="px-3 py-1.5 text-left">Route</th>
                      <th className="px-2 py-1.5 text-right">Req</th>
                      <th className="px-2 py-1.5 text-right">P50</th>
                      <th className="px-2 py-1.5 text-right">P95</th>
                      <th className="px-3 py-1.5 text-right">5xx</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#1a1e25]">
                    {obs.red.routes.slice(0, 8).map((r) => (
                      <tr key={r.route}>
                        <td className="px-3 py-1.5 text-[#eceef1]">{r.route}</td>
                        <td className="px-2 py-1.5 text-right text-[#9aa1ac]">{r.requests}</td>
                        <td className="px-2 py-1.5 text-right text-[#9aa1ac]">{r.p50_ms}ms</td>
                        <td className={`px-2 py-1.5 text-right ${r.p95_ms > 500 ? "text-[#fcd34d]" : "text-[#9aa1ac]"}`}>{r.p95_ms}ms</td>
                        <td className={`px-3 py-1.5 text-right ${r.errors_5xx > 0 ? "text-[#fca5a5]" : "text-[#646b78]"}`}>{r.errors_5xx}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <div className="overflow-x-auto rounded border border-[#23272f]">
                <table className="w-full text-[11px] font-mono">
                  <thead className="bg-[#0e1014] text-[10px] uppercase text-[#929ba9] border-b border-[#1c2027]">
                    <tr>
                      <th className="px-3 py-1.5 text-left">Circuit Breaker</th>
                      <th className="px-2 py-1.5 text-left">State</th>
                      <th className="px-2 py-1.5 text-right">OK / Fail</th>
                      <th className="px-3 py-1.5 text-left">Last Error</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#1a1e25]">
                    {obs.runtime.circuit_breakers.map((cb) => (
                      <tr key={cb.name}>
                        <td className="px-3 py-1.5 text-[#eceef1]">{cb.name}</td>
                        <td className="px-2 py-1.5">
                          <span className={`inline-flex items-center gap-1 ${cb.state === "CLOSED" ? "text-[#6ee7b7]" : cb.state === "HALF_OPEN" ? "text-[#fcd34d]" : "text-[#fca5a5]"}`}>
                            {cb.state === "CLOSED" ? <CheckCircle2 className="h-3 w-3" aria-hidden="true" /> : <AlertTriangle className="h-3 w-3" aria-hidden="true" />}
                            {cb.state}
                          </span>
                        </td>
                        <td className="px-2 py-1.5 text-right text-[#9aa1ac]">{cb.total_ok} / {cb.total_fail}</td>
                        <td className="px-3 py-1.5 text-[#646b78] truncate max-w-[160px]">{cb.last_error || "—"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
            {pb?.alert_health && (
              <div className="flex flex-wrap items-center gap-2 pt-2 border-t border-[#1c2027] text-[10.5px] font-mono">
                <span className="text-[#929ba9] mr-1">Alert &amp; Feed Readiness:</span>
                {Object.entries(pb.alert_health).map(([key, status]) => {
                  const ok = status === "CONFIGURED";
                  return (
                    <span
                      key={key}
                      className={`rounded border px-2 py-0.5 uppercase ${
                        ok
                          ? "border-[#10b981]/30 bg-[#10b981]/10 text-[#6ee7b7]"
                          : "border-[#2a2f3a] bg-[#0e1014] text-[#9aa1ac]"
                      }`}
                    >
                      {key}: {status}
                    </span>
                  );
                })}
              </div>
            )}
          </div>
        )}
      </section>

      {/* Row 2: Quant & Data-Science Diagnostics */}
      <section className="terminal-panel overflow-hidden">
        <div className="px-4 py-3 border-b border-[#23272f] flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Gauge className="h-4 w-4 text-[#9aa1ac]" aria-hidden="true" />
            <h2 className="text-[13px] font-semibold text-[#eceef1]">Quant Diagnostics · Coverage, Collinearity, PSI Drift &amp; Skill</h2>
          </div>
          {diag && (
            <span className="text-[10px] font-mono text-[#929ba9]">
              N={diag.factors.universe_size}
              {diag.factors.effective_factors != null && ` · N_eff=${diag.factors.effective_factors}`}
              {diag.factors.condition_number != null && ` · cond=${diag.factors.condition_number}`}
            </span>
          )}
        </div>

        {diagErr && <p role="alert" className="p-4 text-xs text-[#fca5a5]">{diagErr}</p>}
        {!diag && !diagErr && <p className="p-4 text-xs font-mono text-[#929ba9]">Loading factor diagnostics…</p>}
        {diag && (
          <div className="p-4 space-y-4">
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
              {/* Factor Coverage & PSI Drift */}
              <div className="space-y-2.5">
                <div className="text-[11px] font-semibold text-[#eceef1]">Factor Coverage &amp; Drift (PSI)</div>
                <div className="space-y-1.5">
                  {diag.factors.coverage.map((c) => {
                    const psi = diag.factors.psi_drift[c.factor];
                    return (
                      <div key={c.factor} className="flex items-center gap-2 text-[11px] font-mono">
                        <span className="w-24 text-[#abb2bd] truncate">{c.factor}</span>
                        <div className="flex-1 h-2 rounded bg-[#1a1e25] overflow-hidden">
                          <div
                            className={`h-full ${c.coverage_pct >= 80 ? "bg-[#10b981]" : c.coverage_pct >= 45 ? "bg-[#eab308]" : "bg-[#e5484d]"}`}
                            style={{ width: `${Math.min(100, c.coverage_pct)}%` }}
                          />
                        </div>
                        <span className="w-12 text-right text-[#eceef1]">{c.coverage_pct.toFixed(0)}%</span>
                        {psi ? (
                          <span className={`rounded border px-1.5 py-0.5 text-[9.5px] ${psiTone(psi.status)}`}>
                            PSI {psi.psi.toFixed(2)}
                          </span>
                        ) : (
                          <span className="w-16 text-right text-[10px] text-[#646b78]">—</span>
                        )}
                      </div>
                    );
                  })}
                </div>
                <p className="text-[10.5px] text-[#929ba9]">
                  PSI thresholds: &lt;0.10 stable · 0.10–0.25 moderate · &gt;0.25 shift (vs. first boot refresh baseline). Red bars expose cross-market missingness.
                </p>
              </div>

              {/* Pairwise Correlation Heatmap */}
              <div className="space-y-2.5 overflow-x-auto">
                <div className="flex items-center justify-between">
                  <span className="text-[11px] font-semibold text-[#eceef1]">Factor Correlation Matrix</span>
                  <span className="text-[10px] font-mono text-[#929ba9]">
                    {diag.factors.correlation.high_pairs.length > 0
                      ? `${diag.factors.correlation.high_pairs.length} high-collinearity pair(s) (|r|≥0.70)`
                      : "No |r|≥0.70 redundancy"}
                  </span>
                </div>
                {diag.factors.correlation.labels.length === 0 ? (
                  <p className="text-xs text-[#929ba9]">Insufficient overlapping observations.</p>
                ) : (
                  <table className="text-[9.5px] font-mono border-separate border-spacing-0.5">
                    <thead>
                      <tr>
                        <th />
                        {diag.factors.correlation.labels.map((lbl) => (
                          <th key={lbl} className="px-1 py-0.5 text-[#929ba9] font-normal max-w-[44px] truncate">{lbl.slice(0, 5)}</th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {diag.factors.correlation.labels.map((rowLbl, i) => (
                        <tr key={rowLbl}>
                          <td className="pr-1.5 text-[#abb2bd] whitespace-nowrap">{rowLbl}</td>
                          {diag.factors.correlation.matrix[i].map((val, j) => (
                            <td
                              key={`${rowLbl}-${j}`}
                              className={`px-1.5 py-1 text-center rounded-sm min-w-[38px] ${corrCellColor(val)}`}
                              title={`${rowLbl} vs ${diag.factors.correlation.labels[j]}: ${val ?? "n/a"}`}
                            >
                              {val === null ? "—" : val.toFixed(2)}
                            </td>
                          ))}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </div>
            </div>

            {/* Bottom Strip: Sector Concentration + Brier Skill Score / Reliability + IC Decay */}
            <div className="grid grid-cols-1 md:grid-cols-3 gap-4 pt-3 border-t border-[#1c2027] text-xs">
              <div className="space-y-1.5">
                <div className="text-[11px] font-semibold text-[#eceef1]">Top-Quartile Sector Tilt</div>
                {diag.factors.sector_tilt.length === 0 ? (
                  <p className="text-[#929ba9]">Collecting directional scores…</p>
                ) : (
                  diag.factors.sector_tilt.map((s) => (
                    <div key={s.sector} className="flex items-center justify-between font-mono text-[11px]">
                      <span className="text-[#abb2bd]">{s.sector}</span>
                      <span className={s.concentrated ? "text-[#fcd34d]" : "text-[#eceef1]"}>
                        {s.share_pct.toFixed(1)}% ({s.count}){s.concentrated ? " · HIGH" : ""}
                      </span>
                    </div>
                  ))
                )}
              </div>

              <div className="space-y-1.5">
                <div className="text-[11px] font-semibold text-[#eceef1]">Brier Skill &amp; Reliability</div>
                {diag.calibration.brier_skill_score == null ? (
                  <p className="text-[#929ba9]">
                    {diag.calibration.samples} resolved outcome(s) — requires ≥10 for Brier Skill Score &amp; reliability bins.
                  </p>
                ) : (
                  <div className="space-y-1">
                    <div className="font-mono text-[#eceef1]">
                      BSS: <span className={diag.calibration.brier_skill_score > 0 ? "text-[#6ee7b7]" : "text-[#fca5a5]"}>
                        {diag.calibration.brier_skill_score.toFixed(3)}
                      </span>{" "}
                      <span className="text-[#929ba9]">(BS {diag.calibration.brier_score?.toFixed(4)} vs ref {diag.calibration.brier_ref?.toFixed(4)})</span>
                    </div>
                    <div className="space-y-0.5 pt-1">
                      {diag.calibration.bins.map((b) => (
                        <div key={b.label} className="flex justify-between font-mono text-[10.5px] text-[#abb2bd]">
                          <span>{b.label} (n={b.count})</span>
                          <span>pred {b.avg_prob_pct}% vs act {b.empirical_pct}%</span>
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </div>

              <div className="space-y-1.5">
                <div className="text-[11px] font-semibold text-[#eceef1]">Signal Half-Life · IC Decay (OOS)</div>
                {!diag.ic_decay_profile || diag.ic_decay_profile.length === 0 ? (
                  <p className="text-[#929ba9]">Re-run offline trainer to populate 1d/5d/10d/21d/63d IC decay profile.</p>
                ) : (
                  <div className="space-y-1">
                    {diag.ic_decay_profile.map((row) => (
                      <div key={row.horizon_days} className="flex items-center gap-2 font-mono text-[11px]">
                        <span className="w-8 text-[#929ba9]">{row.horizon_days}d</span>
                        <div className="flex-1 h-1.5 rounded bg-[#1a1e25] overflow-hidden">
                          <div
                            className={`h-full ${row.mean_ic >= 0 ? "bg-[#10b981]" : "bg-[#e5484d]"}`}
                            style={{ width: `${Math.min(100, Math.abs(row.mean_ic) * 600)}%` }}
                          />
                        </div>
                        <span className="w-16 text-right text-[#eceef1]">{row.mean_ic >= 0 ? "+" : ""}{row.mean_ic.toFixed(4)}</span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>
          </div>
        )}
      </section>
    </div>
  );
}
