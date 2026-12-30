"use client";

import { useState } from "react";
import Link from "next/link";
import { AlertTriangle, Download, Play, RefreshCw, Search, Settings, ShieldCheck, X } from "lucide-react";
import { apiPost, apiPut } from "@/lib/api";
import { useFeed } from "@/lib/useFeed";
import { PaperTradeDrawer, type TradeDraft } from "@/components/PaperTradeDrawer";
import { PortfolioXRay } from "@/components/PortfolioXRay";

interface MarketBucket {
  currency: string;
  starting_capital: number;
  equity: number;
  cash: number;
  invested: number;
  unrealized_pnl: number;
  realized_pnl: number;
  heat_pct: number;
  over_heat_cap: boolean;
  sector_weights: { sector: string; notional: number; weight_pct: number; over_cap: boolean }[];
}

interface PortfolioData {
  disclaimer: string;
  settings: {
    starting_capital_inr: number;
    starting_capital_usd: number;
    max_risk_per_trade_pct: number;
    max_portfolio_heat_pct: number;
    max_sector_weight_pct: number;
    max_single_position_pct: number;
  };
  markets: { IN: MarketBucket; US: MarketBucket };
  fx_exposure: { usd_inr_rate: number; inr_share_pct: number; usd_share_pct: number };
  win_rate_pct: number | null;
  closed_count: number;
  open_positions: {
    thesis?: Thesis | null;
    position_id: string;
    symbol: string;
    company_name: string;
    sector: string;
    market: "IN" | "US";
    side: "LONG" | "SHORT";
    qty: number;
    avg_entry: number;
    last_price: number;
    stop_price: number;
    target_price: number | null;
    unrealized_pnl: number;
    unrealized_pnl_pct: number;
    stop_dist_pct: number;
    days_to_next_earnings: number | null;
  }[];
  closed_positions: {
    thesis?: Thesis | null;
    position_id: string;
    symbol: string;
    market: string;
    side: string;
    qty: number;
    avg_entry: number;
    exit_price: number | null;
    est_fees_paid: number;
    realized_pnl: number | null;
  }[];
  alerts: { kind: string; severity: string; symbol: string; message: string }[];
}

interface Thesis {
  premise: string;
  failure_case: string;
  risk_checked: boolean;
  catalysts_checked: boolean;
  process_score: number;
  outcome: string;
  stop: number;
  target: number | null;
  opened: string;
}

interface ScanStatus {
  tier: string;
  universe_size: number;
  as_of_date: string | null;
  count: number;
  stage2_count?: number;
  queue_depth: number;
  rate_limits: { cache_hits: number; cache_misses: number; cache_hit_ratio: number; rate_limit_waits_total: number; cooling_down: string[] };
  rows: {
    symbol: string;
    company_name: string;
    market: "IN" | "US";
    sector: string;
    stage: number;
    price: number;
    change_1d_pct: number;
    mom_12_1_pct: number;
    rsi_14: number;
    rank_score: number;
    pass_reason: string;
  }[];
}

export default function PortfolioPage() {
  const { data, error } = useFeed<PortfolioData>("/api/portfolio");
  const { data: scan } = useFeed<ScanStatus>("/api/scanner/status?limit=30");
  const reload = () => window.dispatchEvent(new Event("bloomlite-refresh"));
  const [draft, setDraft] = useState<TradeDraft | null>(null);
  const [scanning, setScanning] = useState(false);
  const [scanMsg, setScanMsg] = useState("");
  const [closingId, setClosingId] = useState<string | null>(null);
  const [scanMarket, setScanMarket] = useState<"ALL" | "IN" | "US">("ALL");
  const [scanSearch, setScanSearch] = useState("");
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [formSettings, setFormSettings] = useState({
    starting_capital_inr: "500000",
    starting_capital_usd: "10000",
    max_risk_per_trade_pct: "1",
    max_portfolio_heat_pct: "6",
    max_sector_weight_pct: "30",
    max_single_position_pct: "15",
  });

  function openSettings() {
    if (!data) return;
    setFormSettings({
      starting_capital_inr: String(data.settings.starting_capital_inr),
      starting_capital_usd: String(data.settings.starting_capital_usd),
      max_risk_per_trade_pct: String(data.settings.max_risk_per_trade_pct),
      max_portfolio_heat_pct: String(data.settings.max_portfolio_heat_pct),
      max_sector_weight_pct: String(data.settings.max_sector_weight_pct),
      max_single_position_pct: String(data.settings.max_single_position_pct),
    });
    setSettingsOpen(true);
  }

  async function saveSettings() {
    await apiPut("/api/portfolio/settings", {
      starting_capital_inr: Number(formSettings.starting_capital_inr),
      starting_capital_usd: Number(formSettings.starting_capital_usd),
      max_risk_per_trade_pct: Number(formSettings.max_risk_per_trade_pct),
      max_portfolio_heat_pct: Number(formSettings.max_portfolio_heat_pct),
      max_sector_weight_pct: Number(formSettings.max_sector_weight_pct),
      max_single_position_pct: Number(formSettings.max_single_position_pct),
    });
    setSettingsOpen(false);
    reload();
  }

  function exportTradesCsv() {
    if (!data) return;
    const header = "Status,Symbol,Market,Side,Qty,Entry,Exit_Or_Last,Est_Fees,PnL\n";
    const openRows = data.open_positions.map(
      (p) => `OPEN,${p.symbol},${p.market},${p.side},${p.qty},${p.avg_entry},${p.last_price},0,${p.unrealized_pnl}`
    );
    const closedRows = data.closed_positions.map(
      (p) => `CLOSED,${p.symbol},${p.market},${p.side},${p.qty},${p.avg_entry},${p.exit_price ?? ""},${p.est_fees_paid},${p.realized_pnl ?? ""}`
    );
    const blob = new Blob([header + [...openRows, ...closedRows].join("\n")], { type: "text/csv;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "bloomlite-paper-trades.csv";
    a.click();
    URL.revokeObjectURL(url);
  }

  async function handleRunScan() {
    setScanning(true);
    setScanMsg("Running rate-limit-safe bulk scan…");
    try {
      const res = await apiPost<{ stage1_passed: number; stage2_cache_hits: number; chunks_rate_limited: number; elapsed_ms: number }>("/api/scanner/run");
      setScanMsg(
        `Scanned ${res.stage1_passed} stocks in ${(res.elapsed_ms / 1000).toFixed(1)}s · Cache hits: ${res.stage2_cache_hits} · 429s: ${res.chunks_rate_limited}`
      );
      reload();
    } catch (ex) {
      setScanMsg(ex instanceof Error ? ex.message : "Scan failed");
    } finally {
      setScanning(false);
    }
  }

  async function handleClose(positionId: string, lastPrice: number) {
    setClosingId(positionId);
    try {
      await apiPost(`/api/portfolio/positions/${positionId}/close`, { exit_price: lastPrice });
      reload();
    } finally {
      setClosingId(null);
    }
  }

  if (error) return <p role="alert" className="text-sm text-[#fca5a5]">{error}</p>;
  if (!data) return <div className="py-16 text-center text-xs font-mono text-[#929ba9]">Loading paper portfolio…</div>;

  return (
    <div className="space-y-5 tabular-nums">
      <div className="flex flex-wrap items-center justify-between gap-3 pb-3 border-b border-[#1c2027]">
        <div>
          <h1 className="text-lg font-semibold text-[#eceef1]">Paper Portfolio &amp; Bulk Scanner</h1>
          <p className="text-xs text-[#9aa1ac]">
            Risk cap {data.settings.max_risk_per_trade_pct}%/trade · Heat cap {data.settings.max_portfolio_heat_pct}% · Sector cap {data.settings.max_sector_weight_pct}% · {data.disclaimer}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <span className="inline-flex items-center gap-1.5 font-mono text-[#9aa1ac] mr-1">
            <ShieldCheck className="h-4 w-4 text-[#10b981]" aria-hidden="true" />
            FX: IN {data.fx_exposure.inr_share_pct}% / US {data.fx_exposure.usd_share_pct}%
          </span>
          <button
            type="button"
            onClick={exportTradesCsv}
            className="inline-flex items-center gap-1 rounded-md border border-[#23272f] bg-[#111317] px-2.5 py-1.5 text-[11px] text-[#eceef1] hover:border-[#404856] cursor-pointer"
          >
            <Download className="h-3.5 w-3.5" aria-hidden="true" /> Export CSV
          </button>
          <button
            type="button"
            onClick={openSettings}
            className="inline-flex items-center gap-1 rounded-md border border-[#23272f] bg-[#111317] px-2.5 py-1.5 text-[11px] text-[#eceef1] hover:border-[#404856] cursor-pointer"
          >
            <Settings className="h-3.5 w-3.5" aria-hidden="true" /> Settings
          </button>
        </div>
      </div>

      {data.alerts.length > 0 && (
        <div className="terminal-panel border-[#eab308]/35 bg-[#eab308]/[0.06] p-3.5 space-y-1.5 text-xs text-[#fcd34d]">
          {data.alerts.map((a, idx) => (
            <div key={`${a.symbol}-${idx}`} className="flex items-center gap-2">
              <AlertTriangle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span className="font-mono font-semibold">{a.kind}</span>
              <span>{a.message}</span>
            </div>
          ))}
        </div>
      )}

      {/* India & US Capital Summary */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        {(["IN", "US"] as const).map((mkt) => {
          const b = data.markets[mkt];
          const pnl = b.realized_pnl + b.unrealized_pnl;
          return (
            <section key={mkt} className="terminal-panel p-4 space-y-3">
              <div className="flex items-center justify-between">
                <h2 className="text-[13px] font-semibold text-[#eceef1]">{mkt === "IN" ? "India (NSE · INR)" : "United States (NYSE/NASDAQ · USD)"}</h2>
                <span className={`font-mono text-xs font-semibold ${pnl >= 0 ? "text-[#10b981]" : "text-[#f87171]"}`}>
                  {pnl >= 0 ? "+" : ""}{pnl.toLocaleString()} {b.currency}
                </span>
              </div>
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5 text-xs">
                {[
                  ["Equity", b.equity.toLocaleString()],
                  ["Cash", b.cash.toLocaleString()],
                  ["Heat", `${b.heat_pct}%`],
                  ["Closed Win%", data.win_rate_pct != null ? `${data.win_rate_pct}%` : "—"],
                ].map(([lbl, val]) => (
                  <div key={lbl} className="rounded border border-[#1c2027] bg-[#0e1014] px-3 py-2">
                    <div className="text-[10px] uppercase text-[#929ba9]">{lbl}</div>
                    <div className={`font-mono font-semibold mt-0.5 ${lbl === "Heat" && b.over_heat_cap ? "text-[#fca5a5]" : "text-[#eceef1]"}`}>{val}</div>
                  </div>
                ))}
              </div>
              <div className="space-y-1">
                <div className="flex justify-between text-[10.5px] text-[#929ba9]">
                  <span>Portfolio heat (max {data.settings.max_portfolio_heat_pct}%)</span>
                  <span className="font-mono">{b.heat_pct}%</span>
                </div>
                <div className="h-1.5 rounded bg-[#1a1e25] overflow-hidden">
                  <div
                    className={`h-full ${b.over_heat_cap ? "bg-[#e5484d]" : b.heat_pct >= data.settings.max_portfolio_heat_pct * 0.7 ? "bg-[#eab308]" : "bg-[#10b981]"}`}
                    style={{ width: `${Math.min(100, (b.heat_pct / Math.max(data.settings.max_portfolio_heat_pct, 1)) * 100)}%` }}
                  />
                </div>
              </div>
            </section>
          );
        })}
      </div>

      {/* Open Paper Positions */}
      <section className="terminal-panel overflow-hidden">
        <div className="px-4 py-3 border-b border-[#23272f] flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-[13px] font-semibold text-[#eceef1]">Open Paper Positions ({data.open_positions.length})</h2>
          <div className="flex items-center gap-3 text-[11px]">
            <Link href="/analyze" className="text-[#6ee7b7] hover:underline font-medium">Analyze any ticker →</Link>
            <Link href="/signals" className="text-[#9aa1ac] hover:text-[#eceef1]">Browse signals →</Link>
          </div>
        </div>
        {data.open_positions.length === 0 ? (
          <p className="p-4 text-xs text-[#9aa1ac]">No open paper positions yet. Use <Link href="/analyze" className="underline text-[#6ee7b7]">Master Analysis</Link> for any custom ticker or click <strong>Paper Trade</strong> on any stock below.</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-xs font-mono">
              <thead className="text-[10px] uppercase text-[#929ba9] border-b border-[#1c2027]">
                <tr>
                  <th className="px-4 py-2 text-left">Symbol</th>
                  <th className="px-2 py-2 text-left">Side</th>
                  <th className="px-2 py-2 text-right">Qty</th>
                  <th className="px-2 py-2 text-right">Entry</th>
                  <th className="px-2 py-2 text-right">Now</th>
                  <th className="px-2 py-2 text-right">Stop-Loss</th>
                  <th className="px-2 py-2 text-right">Target</th>
                  <th className="px-2 py-2 text-center hidden md:table-cell">Stop → Target</th>
                  <th className="px-2 py-2 text-right">P&amp;L</th>
                  <th className="px-4 py-2 text-right">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#1a1e25]">
                {data.open_positions.map((p) => {
                  const stopPct = p.last_price > 0 ? ((p.stop_price - p.last_price) / p.last_price) * 100 : null;
                  const tgtPct = p.target_price != null && p.last_price > 0 ? ((p.target_price - p.last_price) / p.last_price) * 100 : null;
                  let posPct = 50;
                  if (p.target_price != null && p.stop_price !== p.target_price) {
                    const lo = Math.min(p.stop_price, p.target_price);
                    const hi = Math.max(p.stop_price, p.target_price);
                    posPct = Math.max(4, Math.min(96, ((p.last_price - lo) / Math.max(hi - lo, 1e-6)) * 100));
                  }
                  return (
                  <tr key={p.position_id}>
                    <td className="px-4 py-2.5 text-[#eceef1]">
                      <Link href={`/analyze?symbol=${encodeURIComponent(p.symbol)}`} className="hover:underline font-semibold">{p.symbol}</Link>
                      {typeof p.days_to_next_earnings === "number" && p.days_to_next_earnings <= 14 && (
                        <span className="ml-1.5 text-[10px] text-[#fcd34d]">E:{p.days_to_next_earnings}d</span>
                      )}
                    </td>
                    <td className="px-2 py-2.5 text-[#9aa1ac]">{p.side}</td>
                    <td className="px-2 py-2.5 text-right">{p.qty}</td>
                    <td className="px-2 py-2.5 text-right">{p.avg_entry.toLocaleString()}</td>
                    <td className="px-2 py-2.5 text-right text-[#eceef1]">{p.last_price.toLocaleString()}</td>
                    <td className="px-2 py-2.5 text-right text-[#fca5a5]">
                      <div>{p.stop_price.toLocaleString()}</div>
                      {stopPct != null && <div className="text-[10px] text-[#f87171]/80">{stopPct >= 0 ? "+" : ""}{stopPct.toFixed(1)}%</div>}
                    </td>
                    <td className="px-2 py-2.5 text-right text-[#6ee7b7]">
                      {p.target_price != null ? (
                        <>
                          <div>{p.target_price.toLocaleString()}</div>
                          {tgtPct != null && <div className="text-[10px] text-[#10b981]/80">{tgtPct >= 0 ? "+" : ""}{tgtPct.toFixed(1)}%</div>}
                        </>
                      ) : "—"}
                    </td>
                    <td className="px-2 py-2.5 hidden md:table-cell">
                      {p.target_price != null ? (
                        <div className="relative h-2 w-24 mx-auto rounded-full bg-[#1a1e25] overflow-hidden flex">
                          <div className="h-full bg-[#e5484d]/45" style={{ width: `${posPct}%` }} />
                          <div className="h-full bg-[#10b981]/45" style={{ width: `${100 - posPct}%` }} />
                          <div className="absolute top-0 bottom-0 w-[2px] -ml-[1px] bg-[#eceef1]" style={{ left: `${posPct}%` }} />
                        </div>
                      ) : <span className="text-[#646b78]">—</span>}
                    </td>
                    <td className={`px-2 py-2.5 text-right font-semibold ${p.unrealized_pnl >= 0 ? "text-[#10b981]" : "text-[#f87171]"}`}>
                      {p.unrealized_pnl >= 0 ? "+" : ""}{p.unrealized_pnl.toLocaleString()} ({p.unrealized_pnl_pct >= 0 ? "+" : ""}{p.unrealized_pnl_pct.toFixed(1)}%)
                    </td>
                    <td className="px-4 py-2.5 text-right">
                      <button
                        type="button"
                        disabled={closingId === p.position_id}
                        onClick={() => handleClose(p.position_id, p.last_price)}
                        className="rounded border border-[#23272f] bg-[#0e1014] px-2.5 py-1 text-[10.5px] text-[#eceef1] hover:border-[#404856] cursor-pointer disabled:opacity-40"
                      >
                        Close @ Last
                      </button>
                    </td>
                  </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <section className="terminal-panel p-4 text-xs tabular-nums">
        <h2 className="font-semibold text-[13px]">Thesis journal</h2>
        <p className="my-2 text-[#abb2bd]">Process counts completed entry checks. Outcome uses paper P&amp;L after fees.</p>
        {[...data.open_positions, ...data.closed_positions].map(p => {
          const t = p.thesis;
          return t && <details key={p.position_id} className="border-t border-[#23272f] py-2">
            <summary className="cursor-pointer font-mono">{p.symbol} · {t.opened.slice(0,10)} · {p.side} · Process {t.process_score}/4 · {t.outcome}</summary>
            <div className="space-y-1 text-[#abb2bd] mt-2 break-words">
              <p>Entry {p.avg_entry} · Stop {t.stop} · Target {t.target ?? "—"}</p>
              <p>Thesis · {t.premise || "Unrecorded"}</p>
              <p>Invalidation · {t.failure_case || "Unrecorded"}</p>
              <p>Risk {t.risk_checked ? "checked" : "unchecked"} · Catalysts {t.catalysts_checked ? "checked" : "unchecked"}</p>
            </div>
          </details>;
        })}
        {![...data.open_positions, ...data.closed_positions].some(p => p.thesis) &&
          <p className="text-[#abb2bd]">Use the paper trade drawer to record your first thesis.</p>}
      </section>

      {/* Rate-Limit-Safe Bulk Auto-Scanner Leaders */}
      <section className="terminal-panel overflow-hidden">
        <div className="px-4 py-3 border-b border-[#23272f] flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-[13px] font-semibold text-[#eceef1]">Auto-Scanned Universe Leaders</h2>
            <p className="text-[10.5px] text-[#929ba9]">
              Tier: <span className="font-mono text-[#eceef1]">{scan?.tier ?? "standard"}</span> ({scan?.universe_size ?? 0} stocks)
              {scan?.as_of_date && ` · Last scan ${scan.as_of_date}`}
              {scan && ` · Cache hit ${(scan.rate_limits.cache_hit_ratio * 100).toFixed(0)}%`}
              {scan && scan.queue_depth > 0 && ` · Queue: ${scan.queue_depth}`}
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <label className="relative">
              <Search className="h-3.5 w-3.5 absolute left-2 top-2 text-[#646b78]" aria-hidden="true" />
              <input
                type="search"
                value={scanSearch}
                onChange={(e) => setScanSearch(e.target.value)}
                placeholder="Filter ticker…"
                className="h-7 w-36 rounded-md border border-[#23272f] bg-[#0e1014] pl-7 pr-2 text-[11px] text-[#eceef1] placeholder:text-[#646b78]"
              />
            </label>
            <div className="inline-flex rounded-md border border-[#23272f] bg-[#0e1014] p-0.5 text-[10.5px]">
              {(["ALL", "IN", "US"] as const).map((m) => (
                <button
                  key={m}
                  type="button"
                  onClick={() => setScanMarket(m)}
                  className={`rounded px-2 py-0.5 cursor-pointer ${scanMarket === m ? "bg-[#23272f] text-[#eceef1] font-medium" : "text-[#929ba9] hover:text-[#eceef1]"}`}
                >
                  {m === "ALL" ? "All" : m}
                </button>
              ))}
            </div>
            <button
              type="button"
              disabled={scanning}
              onClick={handleRunScan}
              className="inline-flex items-center gap-1.5 rounded-md bg-[#eceef1] hover:bg-white disabled:opacity-50 text-[#0a0b0d] px-3 py-1.5 text-xs font-semibold cursor-pointer"
            >
              {scanning ? <RefreshCw className="h-3.5 w-3.5 animate-spin" aria-hidden="true" /> : <Play className="h-3.5 w-3.5" aria-hidden="true" />}
              {scanning ? "Scanning…" : "Run Bulk Scan"}
            </button>
          </div>
        </div>

        {scanMsg && <p role="status" className="px-4 py-2 text-xs font-mono text-[#6ee7b7] border-b border-[#1c2027]">{scanMsg}</p>}

        {!scan || scan.rows.length === 0 ? (
          <p className="p-4 text-xs text-[#9aa1ac]">No bulk scan cached yet. Click <strong>Run Bulk Scan</strong> to scan the whole universe safely in 50-stock chunks.</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <thead className="text-[10px] uppercase text-[#929ba9] border-b border-[#1c2027]">
                <tr>
                  <th className="px-4 py-2 text-left">Stock</th>
                  <th className="px-2 py-2 text-right">Price</th>
                  <th className="px-2 py-2 text-right">1D</th>
                  <th className="px-2 py-2 text-right">12-1M</th>
                  <th className="px-2 py-2 text-right">Score</th>
                  <th className="px-2 py-2 text-left hidden md:table-cell">Why it passed</th>
                  <th className="px-4 py-2 text-right">Trade</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#1a1e25] font-mono">
                {scan.rows
                  .filter(
                    (r) =>
                      (scanMarket === "ALL" || r.market === scanMarket) &&
                      `${r.symbol} ${r.company_name}`.toLowerCase().includes(scanSearch.trim().toLowerCase())
                  )
                  .slice(0, 25)
                  .map((r) => (
                  <tr key={r.symbol} className="hover:bg-[#15181e]">
                    <td className="px-4 py-2.5">
                      <Link href={`/stock/${encodeURIComponent(r.symbol)}`} className="text-[#eceef1] font-medium hover:underline">{r.symbol}</Link>
                      <span className="block font-sans text-[10.5px] text-[#929ba9]">{r.company_name} · {r.market} · S{r.stage}</span>
                    </td>
                    <td className="px-2 py-2.5 text-right">{r.price.toLocaleString()}</td>
                    <td className={`px-2 py-2.5 text-right ${r.change_1d_pct >= 0 ? "text-[#10b981]" : "text-[#f87171]"}`}>
                      {r.change_1d_pct >= 0 ? "+" : ""}{r.change_1d_pct.toFixed(2)}%
                    </td>
                    <td className={`px-2 py-2.5 text-right ${r.mom_12_1_pct >= 0 ? "text-[#10b981]" : "text-[#f87171]"}`}>
                      {r.mom_12_1_pct >= 0 ? "+" : ""}{r.mom_12_1_pct.toFixed(1)}%
                    </td>
                    <td className="px-2 py-2.5 text-right text-[#eceef1] font-semibold">{r.rank_score.toFixed(1)}</td>
                    <td className="px-2 py-2.5 font-sans text-[11px] text-[#9aa1ac] hidden md:table-cell">{r.pass_reason}</td>
                    <td className="px-4 py-2.5 text-right">
                      <button
                        type="button"
                        onClick={() =>
                          setDraft({
                            symbol: r.symbol,
                            company_name: r.company_name,
                            market: r.market,
                            sector: r.sector,
                            side: "LONG",
                            entry_price: r.price,
                            stop_price: Number((r.price * 0.94).toFixed(2)),
                            target_price: Number((r.price * 1.12).toFixed(2)),
                          })
                        }
                        className="rounded border border-[#23272f] bg-[#0e1014] px-2.5 py-1 text-[10.5px] font-sans text-[#eceef1] hover:border-[#404856] cursor-pointer"
                      >
                        Paper Trade
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <PortfolioXRay />

      <PaperTradeDrawer draft={draft} onClose={() => setDraft(null)} onCreated={reload} />

      {settingsOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/65"
          role="dialog"
          aria-modal="true"
          aria-label="Portfolio risk settings"
          onClick={() => setSettingsOpen(false)}
        >
          <div className="w-full max-w-md rounded-xl border border-[#2a2f3a] bg-[#111317] p-5 space-y-4" onClick={(e) => e.stopPropagation()}>
            <div className="flex items-center justify-between pb-2 border-b border-[#23272f]">
              <h2 className="text-sm font-semibold text-[#eceef1]">Capital &amp; Risk Guardrails</h2>
              <button type="button" aria-label="Close settings" onClick={() => setSettingsOpen(false)} className="text-[#929ba9] hover:text-[#eceef1] cursor-pointer">
                <X className="h-4 w-4" aria-hidden="true" />
              </button>
            </div>
            <div className="grid grid-cols-2 gap-3 text-xs">
              {(
                [
                  ["starting_capital_inr", "India Capital (INR)"],
                  ["starting_capital_usd", "US Capital (USD)"],
                  ["max_risk_per_trade_pct", "Max Risk / Trade %"],
                  ["max_portfolio_heat_pct", "Max Portfolio Heat %"],
                  ["max_sector_weight_pct", "Max Sector Weight %"],
                  ["max_single_position_pct", "Max Single Position %"],
                ] as const
              ).map(([key, label]) => (
                <label key={key} className="space-y-1">
                  <span className="text-[#929ba9]">{label}</span>
                  <input
                    type="number"
                    step="0.1"
                    value={formSettings[key]}
                    onChange={(e) => setFormSettings((prev) => ({ ...prev, [key]: e.target.value }))}
                    className="w-full rounded border border-[#23272f] bg-[#0a0b0d] px-2.5 py-1.5 font-mono text-[#eceef1]"
                  />
                </label>
              ))}
            </div>
            <div className="flex justify-end gap-2 pt-2 border-t border-[#23272f]">
              <button type="button" onClick={() => setSettingsOpen(false)} className="rounded-md border border-[#23272f] px-3 py-1.5 text-xs text-[#9aa1ac] hover:text-[#eceef1] cursor-pointer">
                Cancel
              </button>
              <button type="button" onClick={() => void saveSettings()} className="rounded-md bg-[#eceef1] hover:bg-white text-[#0a0b0d] px-3 py-1.5 text-xs font-semibold cursor-pointer">
                Save Guardrails
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
