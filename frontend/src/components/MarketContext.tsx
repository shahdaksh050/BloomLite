export interface MarketTelemetry {
  regime_posteriors?: {
    probs: Record<string, number>;
    dominant: string;
    stress_score: number;
    regime_damp: number;
    vol_target_pct: number;
    status?: string;
  };
  nse_fii_dii?: {
    available: boolean;
    trade_date: string | null;
    fii_net_cr: number | null;
    dii_net_cr: number | null;
    combined_net_cr: number | null;
    flow_regime: string;
    status?: string;
  };
}

const flowNumber = new Intl.NumberFormat("en-IN", {
  maximumFractionDigits: 2, minimumFractionDigits: 2, signDisplay: "exceptZero",
});

export function MarketContext({ telemetry }: { telemetry?: MarketTelemetry }) {
  const risk = telemetry?.regime_posteriors;
  const flow = telemetry?.nse_fii_dii;
  const published = flow?.available && flow.trade_date;
  const states = ["CALM", "ELEVATED", "CRISIS"];
  return (
    <div className="terminal-panel grid lg:grid-cols-2 divide-y lg:divide-y-0 lg:divide-x divide-[#23272f] tabular-nums text-xs text-[#aab2bd]">
      <section className="p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-1">
          <h2 className="text-[13px] font-semibold text-[#eceef1]">Regime probabilities</h2>
          {risk && <span className="font-mono text-[11px]">Stress {risk.stress_score.toFixed(1)} / 100</span>}
        </div>
        {risk ? <>
          <div className="flex h-1.5 overflow-hidden rounded-sm bg-[#23272f]" aria-hidden="true">
            {states.map((k, i) => <div key={k} style={{width: `${risk.probs[k] * 100}%`, backgroundColor: ["#10b981","#eab308","#e5484d"][i]}} />)}
          </div>
          <dl className="flex justify-between gap-2">
            {states.map(k => <div key={k} className="flex flex-wrap gap-x-1">
              <dt className="capitalize">{k.toLowerCase()}</dt>
              <dd className="text-[#eceef1] font-mono">{(risk.probs[k] * 100).toFixed(1)}%</dd>
            </div>)}
          </dl>
          <p className="text-[11px]">HMM estimate · {risk.vol_target_pct}% volatility target · {risk.regime_damp.toFixed(3)}× conviction
            {risk.status === "DEGRADED" && <span className="text-[#eab308]"> · DEGRADED · VIX fallback</span>}
          </p>
        </> : <p className="text-[#eab308]">DEGRADED · Regime inputs unavailable</p>}
      </section>
      <section className="p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-1">
          <h2 className="text-[13px] font-semibold text-[#eceef1]">NSE cash flows</h2>
          <span className="text-[11px] font-mono">₹ crore{published && ` · ${published}`}</span>
        </div>
        {published && flow ? <>
          <dl className="grid grid-cols-3 gap-2">
            {([["FII / FPI",flow.fii_net_cr], ["DII",flow.dii_net_cr], ["Combined",flow.combined_net_cr]] as const).map(([name, n]) =>
              <div key={name}><dt className="text-[11px]">{name}</dt>
                <dd className={`font-mono mt-1 text-xs sm:text-sm ${!n ? "text-[#eceef1]" : n > 0 ? "text-[#10b981]" : "text-[#f87171]"}`}>
                  {n == null ? "—" : flowNumber.format(n)}
                </dd>
              </div>
            )}
          </dl>
          <p className="text-[11px]">Net purchases less sales
            {flow.status && flow.status !== "VERIFIED" && <span className="text-[#eab308]"> · {flow.status}</span>}
          </p>
        </> : <p className="text-[#eab308]">DEGRADED · No dated institutional flow report</p>}
      </section>
    </div>
  );
}
