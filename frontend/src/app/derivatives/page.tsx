"use client";

import { useState } from "react";
import { useFeed } from "@/lib/useFeed";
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
  freshness_label: string;
  spot_freshness_label: string;
  spot_status: string;
  chain_source?: string;
  expiry?: string;
  exchange_timestamp?: string | null;
  total_oi_change?: number | null;
  symbol: string;
  spot_price: number;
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

export default function DerivativesPage() {
  const [symbol, setSymbol] = useState("NVDA");

  const { data, error } = useFeed<OptionsData>(`/api/derivatives/${encodeURIComponent(symbol)}`);
  if (error) return <p role="alert">{error}</p>;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3 pb-3 border-b border-[#1c2027]">
        <div>
          <h1 className="text-lg font-semibold text-[#eceef1]">Derivatives — Greeks, GEX &amp; Futures</h1>
          <p className="text-xs text-[#9aa1ac]">
            Live US (yfinance) &amp; India (NSE v3) option chains with 15m cache; modeled BSM fixture fallback when unavailable.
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
          onChange={(e) => setSymbol(e.target.value)}
          aria-label="Select symbol"
          className="rounded-md border border-[#2a2f3a] bg-[#111317] px-3 py-1.5 text-xs font-mono text-[#eceef1] cursor-pointer"
        >
          {SYMBOLS.map((s) => (
            <option key={s} value={s}>{s}</option>
          ))}
        </select>
      </div>

      {data && (
        <>
          <div className="terminal-panel px-4 py-3 text-[12.5px] text-[#9aa1ac]">
            <p className="text-xs text-[#eab308] mb-1">Chain · {data.freshness_label} · Spot · {data.spot_freshness_label} · {data.spot_status}</p>{data.eli10_summary}
          </div>

          <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3 tabular-nums">
            {[
              ["Spot", data.spot_price.toLocaleString()],
              ["Max Pain", data.max_pain.toLocaleString()],
              ["Gamma Flip", data.gamma_flip.toLocaleString()],
              ["Call Wall", data.call_wall.toLocaleString()],
              ["Put Wall", data.put_wall.toLocaleString()],
              ["PCR / Basis", `${data.pcr_oi.toFixed(2)} / ${data.futures_basis_pct.toFixed(2)}%`],
            ].map(([label, val]) => (
              <div key={label} className="terminal-panel px-3.5 py-3">
                <div className="text-[10px] uppercase tracking-wider text-[#929ba9]">{label}</div>
                <div className="text-base font-mono font-semibold text-[#eceef1] mt-1">{val}</div>
              </div>
            ))}
          </div>

          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <div className="terminal-panel p-4">
              <h2 className="text-[13px] font-semibold text-[#eceef1] mb-3">Net Gamma Exposure (GEX)</h2>
              <div className="h-60">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={data.strikes}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#1e222a" />
                    <XAxis dataKey="strike" tick={{ fill: "#929ba9", fontSize: 10 }} />
                    <YAxis tick={{ fill: "#929ba9", fontSize: 10 }} />
                    <Tooltip contentStyle={{ backgroundColor: "#171a20", borderColor: "#2a2f3a", color: "#eceef1", borderRadius: 6 }} />
                    <Bar isAnimationActive={false} dataKey="net_gex">
                      {data.strikes.map((row, idx) => (
                        <Cell key={idx} fill={row.net_gex >= 0 ? "#10b981" : "#e5484d"} />
                      ))}
                    </Bar>
                  </BarChart>
                </ResponsiveContainer>
              </div>
            </div>

            <div className="terminal-panel p-4">
              <h2 className="text-[13px] font-semibold text-[#eceef1] mb-3">Call vs. Put OI Walls</h2>
              <div className="h-60">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={data.strikes}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#1e222a" />
                    <XAxis dataKey="strike" tick={{ fill: "#929ba9", fontSize: 10 }} />
                    <YAxis tick={{ fill: "#929ba9", fontSize: 10 }} />
                    <Tooltip contentStyle={{ backgroundColor: "#171a20", borderColor: "#2a2f3a", color: "#eceef1", borderRadius: 6 }} />
                    <Bar isAnimationActive={false} dataKey="call_oi" fill="#64748b" name="Call OI" />
                    <Bar isAnimationActive={false} dataKey="put_oi" fill="#cbd5e1" name="Put OI" />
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
