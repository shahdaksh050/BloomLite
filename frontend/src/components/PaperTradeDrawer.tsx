"use client";

import { useEffect, useState } from "react";
import { AlertTriangle, X } from "lucide-react";
import { apiPost } from "@/lib/api";

export interface TradeDraft {
  symbol: string;
  company_name: string;
  market: "US" | "IN";
  sector: string;
  side?: "LONG" | "SHORT";
  entry_price: number;
  stop_price: number;
  target_price?: number | null;
  signal_id?: string | null;
}

interface SizePreview {
  symbol: string;
  currency: string;
  qty: number;
  notional_value: number;
  position_weight_pct: number;
  max_loss_estimated: number;
  risk_pct_of_capital: number;
  target_gain_estimated: number | null;
  net_rr_ratio: number | null;
  estimated_fees: number;
  capped_by: string;
  projected_heat_pct: number;
  projected_sector_pct: number;
  warnings: string[];
  plain_english: string;
}

interface XRayPreview {
  before: {
    factor_betas: { market_beta: number; brent_beta: number; fx_inrusd_beta: number; vix_beta: number };
    var_95_1d_pct: number | null;
    avg_pairwise_corr: number | null;
  };
  after: {
    factor_betas: { market_beta: number; brent_beta: number; fx_inrusd_beta: number; vix_beta: number };
    var_95_1d_pct: number | null;
    avg_pairwise_corr: number | null;
  };
  highest_corr_holding: { symbol: string; corr: number } | null;
}

export function PaperTradeDrawer({
  draft,
  onClose,
  onCreated,
}: {
  draft: TradeDraft | null;
  onClose: () => void;
  onCreated?: () => void;
}) {
  const [side, setSide] = useState<"LONG" | "SHORT">(draft?.side ?? "LONG");
  const [entry, setEntry] = useState(draft ? String(draft.entry_price) : "");
  const [stop, setStop] = useState(draft ? String(draft.stop_price) : "");
  const [target, setTarget] = useState(draft?.target_price ? String(draft.target_price) : "");
  const [preview, setPreview] = useState<SizePreview | null>(null);
  const [xrayPrev, setXrayPrev] = useState<XRayPreview | null>(null);
  const [err, setErr] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [premise, setPremise] = useState("");
  const [failure, setFailure] = useState("");
  const [risk, setRisk] = useState(false);
  const [catalysts, setCatalysts] = useState(false);

  useEffect(() => {
    if (!draft) return;
    setSide(draft.side ?? "LONG");
    setPremise("");
    setFailure("");
    setRisk(false);
    setCatalysts(false);
    setEntry(String(draft.entry_price));
    setStop(String(draft.stop_price));
    setTarget(draft.target_price ? String(draft.target_price) : "");
    setPreview(null);
    setXrayPrev(null);
    setErr("");
  }, [draft]);

  useEffect(() => {
    if (!draft) return;
    const eNum = Number(entry);
    const sNum = Number(stop);
    const tNum = target.trim() ? Number(target) : null;
    if (!(eNum > 0 && sNum > 0)) return;
    const id = window.setTimeout(async () => {
      try {
        const res = await apiPost<SizePreview>("/api/portfolio/size-preview", {
          symbol: draft.symbol,
          market: draft.market,
          sector: draft.sector || "OTHER",
          side,
          entry_price: eNum,
          stop_price: sNum,
          target_price: tNum && tNum > 0 ? tNum : null,
        });
        setPreview(res);
        setErr("");
        if (res.qty > 0) {
          apiPost<XRayPreview>("/api/portfolio/xray-preview", {
            symbol: draft.symbol,
            company_name: draft.company_name,
            market: draft.market,
            sector: draft.sector || "OTHER",
            side,
            qty: res.qty,
            entry_price: eNum,
            stop_price: sNum,
            target_price: tNum && tNum > 0 ? tNum : null,
          })
            .then(setXrayPrev)
            .catch(() => setXrayPrev(null));
        } else {
          setXrayPrev(null);
        }
      } catch (ex) {
        setPreview(null);
        setXrayPrev(null);
        setErr(ex instanceof Error ? ex.message : "Could not calculate position size");
      }
    }, 220);
    return () => window.clearTimeout(id);
  }, [draft, side, entry, stop, target]);

  if (!draft) return null;

  async function handleConfirm() {
    if (!draft || !preview || preview.qty <= 0) return;
    setSubmitting(true);
    try {
      await apiPost("/api/portfolio/positions", {
        symbol: draft.symbol,
        company_name: draft.company_name,
        market: draft.market,
        sector: draft.sector || "OTHER",
        side,
        qty: preview.qty,
        entry_price: Number(entry),
        stop_price: Number(stop),
        target_price: target.trim() ? Number(target) : null,
        signal_id: draft.signal_id ?? null,
        thesis: { premise, failure_case: failure, risk_checked: risk, catalysts_checked: catalysts },
      });
      onCreated?.();
      onClose();
    } catch (ex) {
      setErr(ex instanceof Error ? ex.message : "Failed to save paper trade");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-black/60" role="dialog" aria-modal="true" aria-label={`Paper trade ${draft.symbol}`}>
      <div className="w-full max-w-md bg-[#111317] border-l border-[#23272f] h-full p-5 flex flex-col gap-4 overflow-y-auto tabular-nums">
        <div className="flex items-start justify-between gap-2 pb-3 border-b border-[#23272f]">
          <div>
            <h2 className="text-base font-semibold text-[#eceef1]">Paper Trade · {draft.symbol}</h2>
            <p className="text-xs text-[#9aa1ac]">{draft.company_name} · {draft.market} · Simulated only</p>
          </div>
          <button
            type="button"
            aria-label="Close trade drawer"
            onClick={onClose}
            className="h-7 w-7 rounded border border-[#23272f] flex items-center justify-center text-[#9aa1ac] hover:text-[#eceef1] cursor-pointer"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>

        <div className="inline-flex rounded-md border border-[#23272f] bg-[#0e1014] p-0.5 text-xs">
          {(["LONG", "SHORT"] as const).map((s) => (
            <button
              key={s}
              type="button"
              onClick={() => setSide(s)}
              className={`flex-1 rounded py-1.5 font-medium transition-colors cursor-pointer ${
                side === s ? "bg-[#23272f] text-[#eceef1]" : "text-[#929ba9] hover:text-[#eceef1]"
              }`}
            >
              {s === "LONG" ? "Buy (Long)" : "Sell (Short)"}
            </button>
          ))}
        </div>

        <div className="grid grid-cols-3 gap-2.5 text-xs">
          <label className="space-y-1">
            <span className="text-[#929ba9]">Entry</span>
            <input
              type="number"
              step="0.01"
              value={entry}
              onChange={(e) => setEntry(e.target.value)}
              className="w-full rounded border border-[#23272f] bg-[#0a0b0d] px-2.5 py-1.5 font-mono text-[#eceef1]"
            />
          </label>
          <label className="space-y-1">
            <span className="text-[#929ba9]">Stop-Loss</span>
            <input
              type="number"
              step="0.01"
              value={stop}
              onChange={(e) => setStop(e.target.value)}
              className="w-full rounded border border-[#23272f] bg-[#0a0b0d] px-2.5 py-1.5 font-mono text-[#eceef1]"
            />
          </label>
          <label className="space-y-1">
            <span className="text-[#929ba9]">Target</span>
            <input
              type="number"
              step="0.01"
              value={target}
              onChange={(e) => setTarget(e.target.value)}
              placeholder="Optional"
              className="w-full rounded border border-[#23272f] bg-[#0a0b0d] px-2.5 py-1.5 font-mono text-[#eceef1]"
            />
          </label>
        </div>

        {err && <p role="alert" className="text-xs text-[#fca5a5]">{err}</p>}

        {preview && (
          <div className="space-y-3">
            <div className="rounded-md border border-[#23272f] bg-[#0e1014] p-3.5 text-xs leading-relaxed text-[#eceef1]">
              {preview.plain_english}
            </div>

            <div className="grid grid-cols-2 gap-2.5 text-xs">
              {[
                ["Suggested Qty", `${preview.qty} shares`],
                ["Order Value", `${preview.notional_value.toLocaleString()} ${preview.currency}`],
                ["Max Loss (Est.)", `${preview.max_loss_estimated.toLocaleString()} ${preview.currency}`],
                ["Est. Fees", `${preview.estimated_fees.toLocaleString()} ${preview.currency}`],
                ["Risk % / Cap", `${preview.risk_pct_of_capital}% (${preview.capped_by})`],
                ["Net R:R", preview.net_rr_ratio != null ? `${preview.net_rr_ratio.toFixed(2)}:1` : "—"],
                ["Heat After", `${preview.projected_heat_pct}%`],
                ["Sector After", `${preview.projected_sector_pct}%`],
              ].map(([lbl, val]) => (
                <div key={lbl} className="rounded border border-[#1c2027] bg-[#0e1014] px-3 py-2">
                  <div className="text-[10px] uppercase text-[#929ba9]">{lbl}</div>
                  <div className="font-mono font-semibold text-[#eceef1] mt-0.5">{val}</div>
                </div>
              ))}
            </div>

            {xrayPrev && (
              <div className="rounded-md border border-[#23272f] bg-[#0e1014] p-3 space-y-1.5 text-[11px]">
                <div className="text-[10px] uppercase text-[#929ba9]">Book X-Ray (Before → After)</div>
                <div className="flex justify-between font-mono tabular-nums">
                  <span className="text-[#9aa1ac]">1D VaR (95%)</span>
                  <span className="text-[#eceef1]">
                    {xrayPrev.before.var_95_1d_pct?.toFixed(2) ?? "—"}% → {xrayPrev.after.var_95_1d_pct?.toFixed(2) ?? "—"}%
                  </span>
                </div>
                <div className="flex justify-between font-mono tabular-nums">
                  <span className="text-[#9aa1ac]">Market β</span>
                  <span className="text-[#eceef1]">
                    {xrayPrev.before.factor_betas.market_beta.toFixed(2)} → {xrayPrev.after.factor_betas.market_beta.toFixed(2)}
                  </span>
                </div>
                <div className="flex justify-between font-mono tabular-nums">
                  <span className="text-[#9aa1ac]">Brent β</span>
                  <span className="text-[#eceef1]">
                    {xrayPrev.before.factor_betas.brent_beta.toFixed(2)} → {xrayPrev.after.factor_betas.brent_beta.toFixed(2)}
                  </span>
                </div>
                {xrayPrev.highest_corr_holding && (
                  <div className="flex justify-between font-mono tabular-nums">
                    <span className="text-[#9aa1ac]">Top Corr Holding</span>
                    <span className={Math.abs(xrayPrev.highest_corr_holding.corr) >= 0.7 ? "text-[#f4a4a7]" : "text-[#eceef1]"}>
                      {xrayPrev.highest_corr_holding.symbol} ({xrayPrev.highest_corr_holding.corr >= 0 ? "+" : ""}{xrayPrev.highest_corr_holding.corr.toFixed(2)})
                    </span>
                  </div>
                )}
              </div>
            )}

            {preview.warnings.length > 0 && (
              <div className="rounded-md border border-[#eab308]/30 bg-[#eab308]/10 p-3 space-y-1 text-xs text-[#fcd34d]">
                {preview.warnings.map((w) => (
                  <div key={w} className="flex items-start gap-1.5">
                    <AlertTriangle className="h-3.5 w-3.5 shrink-0 mt-0.5" aria-hidden="true" />
                    <span>{w}</span>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}

        <fieldset className="text-xs text-[#abb2bd] space-y-2">
          <legend className="text-[#eceef1] font-semibold">Pre-mortem · saved at entry</legend>
          <label className="block">What needs to happen?
            <textarea maxLength={500} value={premise} onChange={e => setPremise(e.target.value)}
              className="block w-full mt-1 rounded border border-[#23272f] bg-[#0a0b0d] p-2" />
          </label>
          <label className="block">What would invalidate this trade?
            <textarea maxLength={500} value={failure} onChange={e => setFailure(e.target.value)}
              className="block w-full mt-1 rounded border border-[#23272f] bg-[#0a0b0d] p-2" />
          </label>
          <label className="block cursor-pointer"><input type="checkbox" checked={risk}
            onChange={e => setRisk(e.target.checked)} /> Reviewed size, stop and maximum loss</label>
          <label className="block cursor-pointer"><input type="checkbox" checked={catalysts}
            onChange={e => setCatalysts(e.target.checked)} /> Checked earnings and macro dates</label>
        </fieldset>
        <div className="mt-auto pt-3 border-t border-[#23272f] space-y-2">
          <button
            type="button"
            disabled={!preview || preview.qty <= 0 || submitting}
            onClick={handleConfirm}
            className="w-full rounded-md bg-[#eceef1] hover:bg-white disabled:opacity-40 text-[#0a0b0d] py-2 text-xs font-semibold transition-colors cursor-pointer"
          >
            {submitting ? "Saving..." : preview && preview.qty > 0 ? `Open Paper Trade (${preview.qty} shares)` : "Enter valid Entry & Stop"}
          </button>
          <p className="text-[10.5px] text-center text-[#929ba9]">Paper simulation only · Fees are estimated · Not registered advice</p>
        </div>
      </div>
    </div>
  );
}
