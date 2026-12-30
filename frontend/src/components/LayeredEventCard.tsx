"use client";

import Link from "next/link";
import { useState } from "react";
import { safeExternalUrl } from "@/lib/safeUrl";
import { ArrowUpRight } from "lucide-react";
import type { VerifiedEvent } from "@/lib/api";
import { TrustBadge } from "./Badges";

export function LayeredEventCard({ event, onCompare }: { event: VerifiedEvent; onCompare?: () => void }) {
  const p = event.provenance;
  const verified = p.status === "VERIFIED" && p.source_tier !== "T4_UNVERIFIED"
    && !["SYNTHETIC_FIXTURE", "UNKNOWN"].includes(p.freshness_label);
  const canCompare = (verified || p.status === "CORROBORATING")
    && Boolean(event.impacts.length || event.exposures?.length);
  const [layer, setLayer] = useState<1 | 2 | 3>(1);

  return (
    <article className="py-3.5 px-4 border-b border-[#1d2129] last:border-b-0 hover:bg-[#14171d] transition-colors">
      <div className="flex flex-wrap items-center justify-between gap-2 mb-1.5">
        <div className="flex flex-wrap items-center gap-2">
          <TrustBadge provenance={event.provenance} />
          <span className="text-[10px] font-mono uppercase tracking-wider text-[#929ba9]">
            {event.category} · {event.region} · {event.severity}
          </span>
        </div>

        <div className="inline-flex rounded-md border border-[#23272f] bg-[#0e1014] p-0.5 text-[10.5px]">
          {(
            [
              [1, "Summary"],
              [2, "Impact"],
              [3, "Source"],
            ] as const
          ).map(([id, name]) => (
            <button
              key={id}
              aria-pressed={layer === id}
              onClick={() => setLayer(id)}
              className={`rounded px-2 py-0.5 transition-colors cursor-pointer focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-[#404856] ${
                layer === id ? "bg-[#23272f] text-[#eceef1] font-medium" : "text-[#929ba9] hover:text-[#eceef1]"
              }`}
            >
              {name}
            </button>
          ))}
        </div>
      </div>

      <h3 className="text-[13.5px] font-medium leading-snug text-[#eceef1]">{event.summary.headline}</h3>

      {layer === 1 && (
        <p className="text-[12.5px] text-[#9aa1ac] leading-relaxed mt-1 line-clamp-2">{event.summary.eli10}</p>
      )}

      {layer === 2 && (
        <div className="mt-2 space-y-2">
          <p className="text-[12.5px] text-[#9aa1ac] leading-relaxed">{event.summary.investor_detail}</p>
          {!verified && <p className="text-xs text-[#f5ca62]">Stock projections withheld · {p.status}</p>}
          {canCompare && (onCompare
            ? <button onClick={onCompare} className="text-xs hover:underline">Compare exposed stocks →</button>
            : <Link prefetch={false} href={`/gods-eye?event=${encodeURIComponent(event.event_id)}`} className="inline-block text-xs hover:underline">Compare exposed stocks →</Link>)}
          {verified && event.impacts.length > 0 && (
            <div className="flex flex-wrap gap-1.5">
              {event.impacts.slice(0, 6).map((b) => (
                <Link
                  key={`${event.event_id}-${b.symbol}`}
                  prefetch={false}
                  href={`/stock/${encodeURIComponent(b.symbol)}`}
                  className="inline-flex items-center gap-1.5 rounded border border-[#23272f] bg-[#0a0b0d] px-2 py-1 text-[11px] font-mono hover:border-[#404856]"
                >
                  <span className="text-[#eceef1]">{b.symbol}</span>
                  <span className={b.p50_pct >= 0 ? "text-[#10b981]" : "text-[#f87171]"}>
                    {b.p50_pct >= 0 ? "+" : ""}{b.p50_pct.toFixed(1)}%
                  </span>
                </Link>
              ))}
            </div>
          )}
        </div>
      )}

      {layer === 3 && (
        <div className="mt-2 rounded-md border border-[#23272f] bg-[#0a0b0d] p-2.5 text-[11px] space-y-1 font-mono text-[#9aa1ac]">
          <div>{new Date(event.provenance.published_at_utc).toLocaleString()}</div>
          <div>source: {event.provenance.source_name}</div>
          <div className="break-all">sha256: {event.provenance.raw_sha256}</div>
          <div>
            verifier: {event.summary.llm_provider} · passed={String(event.summary.verifier_passed)} · {event.latency_ms}ms
          </div>
          <a
            href={safeExternalUrl(event.provenance.source_url)}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-1 text-[#eceef1] hover:underline font-sans pt-0.5"
          >
            Open source <ArrowUpRight className="h-3 w-3" />
          </a>
        </div>
      )}
    </article>
  );
}
