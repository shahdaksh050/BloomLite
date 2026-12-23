import { AlertTriangle, CheckCircle2, HelpCircle } from "lucide-react";
import type { Provenance, TradeSignal } from "@/lib/api";

export function TrustBadge({ provenance }: { provenance: Provenance }) {
  const tierLabel = {
    T1_REGULATORY: "T1 Official",
    T2_COMPANY_IR: "T2 Primary",
    T3_CORROBORATED_WIRE: "T3 Wire",
    T4_UNVERIFIED: "T4 Unverified",
  }[provenance.source_tier];

  const isCritical =
    provenance.status === "CONFLICTING" ||
    provenance.status === "DEGRADED";
  const isStale = provenance.status === "STALE";
  const isUnverified =
    provenance.source_tier === "T4_UNVERIFIED" ||
    provenance.status === "CORROBORATING";

  const color = isCritical
    ? "border-[#e5484d]/35 text-[#f28b8f] bg-[#e5484d]/10"
    : provenance.source_tier === "T1_REGULATORY" && !isStale
    ? "border-[#10b981]/30 text-[#6ee7b7] bg-[#10b981]/[0.08]"
    : isStale
    ? "border-[#eab308]/35 text-[#fcd34d] bg-[#eab308]/10"
    : isUnverified
    ? "border-[#eab308]/20 text-[#d4b663] bg-[#eab308]/[0.05]"
    : "border-[#2a2f3a] text-[#9aa1ac] bg-[#171a20]";

  return (
    <span className={`inline-flex items-center gap-1 rounded-md border px-1.5 py-0.5 text-[10px] font-mono uppercase tracking-wide ${color}`}>
      {isCritical || isStale || isUnverified ? (
        <AlertTriangle className="h-2.5 w-2.5 shrink-0" aria-hidden="true" />
      ) : (
        <CheckCircle2 className="h-2.5 w-2.5 shrink-0" aria-hidden="true" />
      )}
      {tierLabel} · {provenance.freshness_label}
      {provenance.status !== "VERIFIED" && <span>· {provenance.status}</span>}
    </span>
  );
}

export function SignalPill({ signal }: { signal: Pick<TradeSignal, "action" | "conviction"> & Partial<Pick<TradeSignal, "freshness_label" | "data_status">> }) {
  const styles: Record<string, string> = {
    STRONG_BULLISH: "border-[#10b981]/40 text-[#6ee7b7] bg-[#10b981]/10",
    BULLISH: "border-[#10b981]/25 text-[#34d399] bg-[#10b981]/[0.06]",
    NEUTRAL_WATCH: "border-[#2a2f3a] text-[#9aa1ac] bg-[#171a20]",
    BEARISH: "border-[#e5484d]/25 text-[#f87171] bg-[#e5484d]/[0.06]",
    STRONG_BEARISH: "border-[#e5484d]/40 text-[#fca5a5] bg-[#e5484d]/10",
    HEDGE_VOL: "border-[#eab308]/35 text-[#fcd34d] bg-[#eab308]/10",
    INSUFFICIENT_DATA: "border-[#2a2f3a] text-[#929ba9] bg-[#111317]",
  };
  const label: Record<string, string> = {
    STRONG_BULLISH: "Strong Long",
    BULLISH: "Long Bias",
    NEUTRAL_WATCH: "Watch",
    BEARISH: "Short Bias",
    STRONG_BEARISH: "Strong Short",
    HEDGE_VOL: "Hedge Vol",
    INSUFFICIENT_DATA: "No Signal",
  };

  return (
    <span
      className={`inline-flex flex-wrap items-center gap-1 rounded border px-2 py-0.5 text-[10.5px] font-medium tabular-nums ${
        styles[signal.action] || styles.NEUTRAL_WATCH
      }`}
    >
      {signal.action === "INSUFFICIENT_DATA" && <HelpCircle className="h-2.5 w-2.5" />}
      {label[signal.action] || signal.action}
      {signal.freshness_label && <span className="font-mono">{signal.freshness_label}</span>}
      {signal.data_status && signal.data_status !== "VERIFIED" && <span className="font-mono text-[#eab308]">{signal.data_status}</span>}
      {signal.conviction > 0 && <span className="opacity-75 font-mono">{signal.conviction}%</span>}
    </span>
  );
}
