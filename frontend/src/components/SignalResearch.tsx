import type { TradeSignal } from "@/lib/api";

const pillars = [
  ["momentum", "Momentum"], ["stability", "Stability"],
  ["financial_health", "Financial health"], ["upside", "Upside"],
];

export function eligible(s: TradeSignal) {
  return s.action !== "INSUFFICIENT_DATA" && s.data_status === "VERIFIED"
    && ["LIVE", "DELAYED_15M", "EOD"].includes(s.freshness_label);
}

export function allocation(s: TradeSignal) {
  return eligible(s) && s.suggested_position_pct != null ? `${s.suggested_position_pct.toFixed(2)}%` : "—";
}

export function agreement(s: TradeSignal) {
  return eligible(s) && (s.active_vectors ?? 2) >= 2 && s.triangulation_score != null ? `${Math.round(s.triangulation_score * 100)}%` : "—";
}

const label = "text-[10px] uppercase tracking-wider text-[#9aa1ac]";
const price = (n?: number | null) => n?.toLocaleString("en-US", { maximumFractionDigits: 2 }) ?? "—";

export function SignalResearch({ signal: s }: { signal: TradeSignal }) {
  if (!eligible(s)) return (
    <div role="status" className="text-xs leading-5 text-[#eab308]">
      {s.key_risks[0] || "Insufficient verified data for this forecast."}
    </div>
  );
  const directional = s.action.endsWith("BULLISH") || s.action.endsWith("BEARISH");
  const thesis = Array.from(new Set([s.variant_perception, ...s.key_drivers].filter(Boolean)));
  return (
    <div className="space-y-4 text-xs text-[#abb2bd] tabular-nums">
      <dl className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-x-3 gap-y-4">
        {[
          ["Suggested Size", allocation(s)],
          [s.active_vectors == null ? "Signal Agreement" : "Agreement · " + s.active_vectors + "/5 signals", agreement(s)],
          ...(directional ? [
          ["Buy / Entry Zone", `${price(s.entry_zone_low)} – ${price(s.entry_zone_high)}`],
          ["Stop-Loss (Exit if wrong)", price(s.invalidation_price)],
          ["Profit Target", `${price(s.target_band_low)} – ${price(s.target_band_high)}`],
          ["Reward vs. Risk", s.risk_reward_ratio == null ? "—" : `${s.risk_reward_ratio.toFixed(2)} : 1`],
          ] : [
            ["Horizon", s.horizon],
            ["Median return", s.median_return_pct == null ? "—" : s.median_return_pct.toFixed(2) + "%"],
            ["Forecast low", s.expected_range_pct[0].toFixed(2) + "%"],
            ["Forecast high", s.expected_range_pct[1].toFixed(2) + "%"],
          ]),
        ].map(([name, value]) => (
          <div key={name}><dt className={label}>{name}</dt>
            <dd className="font-mono text-[#eceef1] mt-1 text-[13px]">{value}</dd>
          </div>
        ))}
      </dl>
      <div className="grid gap-5 md:grid-cols-[1fr_1.45fr_1.15fr] pt-3 border-t border-[#272b34] leading-5">
        <div>
          <h3 className="text-[#eceef1] font-semibold mb-2">4-Axis Health Score <span className="font-normal text-[#9aa1ac]">/ 100</span></h3>
          {pillars.map(([key, name]) => {
            const score = s.xvary_pillars?.[key];
            return <div key={key} className="grid grid-cols-[7rem_1fr_2rem] items-center gap-2 py-0.5">
              {name}
              <div className="rounded-sm h-1 bg-[#292f38] overflow-hidden">
                {score != null && <div className="bg-[#cdd3dc] h-full" style={{ width: `${score}%` }} />}
              </div>
              <span className="font-mono text-right text-[#eceef1]">{score ?? "—"}</span>
            </div>;
          })}
          <p className="pt-2 font-mono">Alpha {s.alpha_zscore != null ? `${s.alpha_zscore.toFixed(2)}σ` : "—"}</p>
        </div>
        <div>
          <h3 className="text-[#eceef1] font-semibold mb-2">Research thesis</h3>
          {thesis.map(t => <p key={t}>{t}</p>)}
          {s.adversarial_case && <><h3 className="font-semibold text-[#eceef1] mt-2">What could go wrong</h3><p>{s.adversarial_case}</p></>}
        </div>
        <div>
          <h3 className="text-[#eceef1] font-semibold mb-2">When to re-check</h3>
          <ul className="list-disc pl-4 space-y-1">{(s.kill_criteria?.length ? s.kill_criteria : s.key_risks).map(t => <li key={t}>{t}</li>)}</ul>
        </div>
      </div>
      <div className="border-t border-[#272b34] pt-3 space-y-1 leading-5">
        <p><span className="font-mono text-[#eceef1]">{s.horizon} · {s.evidence_event_ids?.length ? "Catalyst" : s.alpha_zscore != null ? "Factor" : "Momentum"}</span>
          {" · "}Return band (p10 / p90) {s.expected_range_pct[0].toFixed(2)}% / {s.expected_range_pct[1].toFixed(2)}%
          {directional && s.cost_round_trip_bps != null && ` · Round-trip cost ${s.cost_round_trip_bps} bps`}
        </p>
        <p>Size is a volatility-adjusted estimate as a share of portfolio value. {s.derivatives_playbook}</p>
      </div>
    </div>
  );
}
