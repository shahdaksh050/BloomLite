"use client";

import { Suspense, useState } from "react";
import { useSearchParams } from "next/navigation";
import { useFeed } from "@/lib/useFeed";
import { OptionLab } from "@/components/OptionLab";
import { Bar, BarChart, CartesianGrid, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

interface StrikeRow {
  strike: number;
  call_oi: number;
  put_oi: number;
  call_delta: number;
  put_delta: number;
  net_gex: number;
  call_price: number;
  put_price: number;
}

interface OptionsData {
  risk_free_rate: number;
  rate_source: string;
  days_to_expiry: number;
  dividend_yield_pct: number | null;
  modeled_prices: boolean;
  skew_rank: {percentile: number | null; samples: number; tenor?: number} | null;
  freshness_label: string;
  spot_freshness_label: string;
  spot_status: string;
  chain_source?: string;
  chain_status?: string;
  expiry?: string;
  exchange_timestamp?: string | null;
  total_oi_change?: number | null;
  symbol: string;
  spot_price: number;
  atm_iv_pct: number;
  atm_iv_observed: boolean;
  realized_vol_63d_pct: number | null;
  skew_25d_pct: number | null;
  vrp_pct: number | null;
  net_vanna_total: number;
  net_charm_total: number;
  vanna_regime: string;
  max_pain: number;
  gamma_flip: number;
  call_wall: number;
  put_wall: number;
  pcr_oi: number;
  futures_basis_pct: number;
  eli10_summary: string;
  strikes: StrikeRow[];
}

const SYMBOLS = ["NVDA", "SPY", "QQQ", "AAPL", "TSLA", "^NSEI", "^NSEBANK", "RELIANCE.NS", "HDFCBANK.NS", "TCS.NS", "INFY.NS", "SBIN.NS", "ONGC.NS", "HAL.NS"];

const points = (v?: number | null) => v == null ? "—" : `${v > 0 ? "+" : ""}${v.toFixed(2)} pts`;
const pct = (v?: number | null) => v == null ? "—" : `${v.toFixed(2)}%`;

export default function DerivativesPage() {
  return <Suspense fallback={<p role="status">Loading chain…</p>}><ChainRoute /></Suspense>;
}

function ChainRoute() {
  const param = useSearchParams().get("symbol");
  const initial = param && /^[A-Z0-9.^&=-]{1,24}$/.test(param) ? param : "NVDA";
  return <OptionsChain key={initial} initial={initial} />;
}

function OptionsChain({ initial }: { initial: string }) {
  const [symbol, setSymbol] = useState(initial);
  const [tenor, setTenor] = useState(14);

  const { data, error } = useFeed<OptionsData>(`/api/derivatives/${encodeURIComponent(symbol)}` +
    (tenor === 14 ? "" : "?days_to_expiry=" + tenor));
  const fixture = data?.chain_source === "modeled_fixture" || data?.freshness_label === "SYNTHETIC_FIXTURE";

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3 pb-3 border-b border-[#1c2027]">
        <div>
          <h1 className="text-lg font-semibold text-[#eceef1]">Derivatives — Greeks, GEX &amp; Futures</h1>
          <p className="text-xs text-[#9aa1ac]">
            US and NSE chains · 15-minute cache · Greeks and exposure are model estimates.
            {data?.chain_source && (
              <span className="ml-2 font-mono text-[#eceef1]">
                [
                {data.chain_source === "nse_live"
                  ? `LIVE NSE CHAIN · exp ${data.expiry}${data.exchange_timestamp ? ` · ${data.exchange_timestamp}` : ""}`
                  : data.chain_source === "yfinance_live"
                  ? `LIVE US CHAIN · exp ${data.expiry}`
                  : "MODELED FIXTURE"}
                ]
              </span>
            )}
          </p>
        </div>

        <select
          value={symbol}
          onChange={(e) => { setSymbol(e.target.value); setTenor(14); }}
          aria-label="Select symbol"
          className="rounded-md border border-[#2a2f3a] bg-[#111317] px-3 py-1.5 text-xs font-mono text-[#eceef1] cursor-pointer"
        >
          {!SYMBOLS.includes(initial) && <option value={initial}>{initial}</option>}
          {SYMBOLS.map((s) => (
            <option key={s} value={s}>{s}</option>
          ))}
        </select>
      </div>

      {error && <p role="alert">{error}</p>}
      {!error && !data && <p role="status" className="text-xs text-[#abb2bd]">Loading {symbol} option chain…</p>}
      {data && (
        <>
          <div className="terminal-panel px-4 py-3 text-[12.5px] text-[#9aa1ac]">
            <p className="text-xs text-[#eab308] mb-1">Chain · {data.chain_status} · {data.freshness_label} · Spot · {data.spot_freshness_label} · {data.spot_status}</p>{data.eli10_summary}
          </div>

          <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3 tabular-nums">
            {[
              ["Spot", data.spot_price.toLocaleString()],
              ["Max Pain", data.max_pain.toLocaleString()],
              ["Gamma Flip", data.gamma_flip.toLocaleString()],
              ["Call Wall", data.call_wall.toLocaleString()],
              ["Put Wall", data.put_wall.toLocaleString()],
              ["PCR / Fair basis", `${data.pcr_oi.toFixed(2)} / ${data.futures_basis_pct.toFixed(2)}%`],
            ].map(([label, val]) => (
              <div key={label} className="terminal-panel px-3.5 py-3">
                <div className="text-[10px] uppercase tracking-wider text-[#929ba9]">{label}</div>
                <div className="text-base font-mono font-semibold text-[#eceef1] mt-1">{val}</div>
              </div>
            ))}
          </div>

          <section className="terminal-panel p-4 space-y-3 tabular-nums">
            <div className="flex flex-wrap gap-2 items-center justify-between">
              <h2 className="text-[13px] font-semibold text-[#eceef1]">Volatility &amp; dealer exposure</h2>
              <span className="text-[11px] text-[#abb2bd] font-mono">{data.vanna_regime?.replaceAll("_", " ")}</span>
            </div>
            <dl className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-4 text-[11px] text-[#aab2bd]">
              {[
                [data.atm_iv_observed ? "ATM IV" : "ATM IV estimate", pct(data.atm_iv_pct)],
                ["63d realized vol", pct(data.realized_vol_63d_pct)],
                ["VRP · IV − realized", points(data.vrp_pct)],
                ["25Δ skew · put − call", points(data.skew_25d_pct)],
                ["Net vanna", data.net_vanna_total?.toLocaleString() ?? "—"],
                ["Net charm", data.net_charm_total?.toLocaleString() ?? "—"],
              ].map(([name,value]) => <div key={name}><dt>{name}</dt>
                <dd className="text-sm font-mono text-[#eceef1] mt-1">{value}</dd>
              </div>)}
            </dl>
            <p className="text-[11px] text-[#aab2bd] leading-5">
              {fixture ? "SYNTHETIC_FIXTURE · Chain values are simulated." : "Skew uses available strikes near 25 delta."}
              {" "}VRP requires observed ATM volatility and 63 daily returns. Vanna and charm estimate how delta responds to volatility and time.
            </p>
          </section>

          <OptionLab chain={data} choose={setTenor} />

          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <div className="terminal-panel p-4">
              <div className="flex items-center justify-between mb-3">
                <h2 className="text-[13px] font-semibold text-[#eceef1]">Net Gamma Exposure (GEX)</h2>
                <div className="flex items-center gap-3 text-[10px] font-mono text-[#929ba9]">
                  <span className="inline-flex items-center gap-1"><span className="h-2 w-2 rounded-xs bg-[#10b981]" />+GEX</span>
                  <span className="inline-flex items-center gap-1"><span className="h-2 w-2 rounded-xs bg-[#e5484d]" />-GEX</span>
                </div>
              </div>
              <div className="h-60">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={data.strikes}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#1e222a" />
                    <XAxis dataKey="strike" tick={{ fill: "#929ba9", fontSize: 10 }} />
                    <YAxis tick={{ fill: "#929ba9", fontSize: 10 }} />
                    <Tooltip
                      cursor={{ fill: "rgba(255, 255, 255, 0.05)" }}
                      contentStyle={{ backgroundColor: "#171a20", borderColor: "#2a2f3a", color: "#eceef1", borderRadius: 6 }}
                      labelStyle={{ color: "#eceef1", fontWeight: 600 }}
                      itemStyle={{ color: "#cfd5de" }}
                    />
                    <Bar isAnimationActive={false} dataKey="net_gex" name="Net GEX" radius={[2, 2, 0, 0]}>
                      {data.strikes.map((row, idx) => (
                        <Cell key={idx} fill={row.net_gex >= 0 ? "#10b981" : "#e5484d"} fillOpacity={0.85} />
                      ))}
                    </Bar>
                  </BarChart>
                </ResponsiveContainer>
              </div>
            </div>

            <div className="terminal-panel p-4">
              <div className="flex items-center justify-between mb-3">
                <h2 className="text-[13px] font-semibold text-[#eceef1]">Call vs. Put OI Walls</h2>
                <div className="flex items-center gap-3 text-[10px] font-mono text-[#929ba9]">
                  <span className="inline-flex items-center gap-1"><span className="h-2 w-2 rounded-xs bg-[#10b981]" />Call OI</span>
                  <span className="inline-flex items-center gap-1"><span className="h-2 w-2 rounded-xs bg-[#e5484d]" />Put OI</span>
                </div>
              </div>
              <div className="h-60">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={data.strikes}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#1e222a" />
                    <XAxis dataKey="strike" tick={{ fill: "#929ba9", fontSize: 10 }} />
                    <YAxis tick={{ fill: "#929ba9", fontSize: 10 }} />
                    <Tooltip
                      cursor={{ fill: "rgba(255, 255, 255, 0.05)" }}
                      contentStyle={{ backgroundColor: "#171a20", borderColor: "#2a2f3a", color: "#eceef1", borderRadius: 6 }}
                      labelStyle={{ color: "#eceef1", fontWeight: 600 }}
                      itemStyle={{ color: "#cfd5de" }}
                    />
                    <Bar isAnimationActive={false} dataKey="call_oi" fill="#10b981" fillOpacity={0.85} radius={[2, 2, 0, 0]} name="Call OI" />
                    <Bar isAnimationActive={false} dataKey="put_oi" fill="#e5484d" fillOpacity={0.85} radius={[2, 2, 0, 0]} name="Put OI" />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            </div>
          </div>

          <div className="terminal-panel overflow-x-auto">
            <table className="w-full text-[11.5px] font-mono tabular-nums">
              <thead className="text-[#929ba9] border-b border-[#23272f]">
                <tr>
                  <th className="p-2.5 text-left">Call Px</th>
                  <th className="p-2.5 text-left">Call Δ</th>
                  <th className="p-2.5 text-right">Call OI</th>
                  <th className="p-2.5 text-center text-[#eceef1]">Strike</th>
                  <th className="p-2.5 text-left">Put OI</th>
                  <th className="p-2.5 text-right">Put Δ</th>
                  <th className="p-2.5 text-right">Put Px</th>
                  <th className="p-2.5 text-right">Net GEX</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#1a1e25]">
                {data.strikes.map((st) => (
                  <tr key={st.strike} className="hover:bg-[#171a20]">
                    <td className="p-2.5">{st.call_price.toFixed(2)}</td>
                    <td className="p-2.5 text-[#929ba9]">{st.call_delta.toFixed(2)}</td>
                    <td className="p-2.5 text-right text-[#9aa1ac]">{st.call_oi.toLocaleString()}</td>
                    <td className="p-2.5 text-center font-semibold bg-[#171a20]">{st.strike.toLocaleString()}</td>
                    <td className="p-2.5 text-[#9aa1ac]">{st.put_oi.toLocaleString()}</td>
                    <td className="p-2.5 text-right text-[#929ba9]">{st.put_delta.toFixed(2)}</td>
                    <td className="p-2.5 text-right">{st.put_price.toFixed(2)}</td>
                    <td className={`p-2.5 text-right font-medium ${st.net_gex >= 0 ? "text-[#10b981]" : "text-[#f87171]"}`}>
                      {st.net_gex.toLocaleString()}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </div>
  );
}
