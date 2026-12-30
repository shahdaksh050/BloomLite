"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import {
  ArrowRight,
  Bell,
  Command,
  Keyboard,
  Play,
  RefreshCw,
  Search,
  X,
} from "lucide-react";
import { apiGet, apiPost } from "@/lib/api";

interface ScanItem {
  symbol: string;
  company_name: string;
  market: "IN" | "US";
  price: number;
  change_1d_pct: number;
  rank_score: number;
}

interface PaletteItem {
  id: string;
  group: "Actions" | "Pages" | "Stocks";
  title: string;
  subtitle?: string;
  badge?: string;
  badgeTone?: "bull" | "bear" | "muted";
  keywords: string;
  run: () => void | Promise<void>;
}

const ROUTES: { href: string; label: string; key: string; desc: string }[] = [
  { href: "/", label: "Overview", key: "G O", desc: "Morning brief, Today's Playbook & 3D map" },
  { href: "/analyze", label: "Master Analysis", key: "G A", desc: "Type any ticker for one master conviction & trade plan" },
  { href: "/screener", label: "Screener", key: "G S", desc: "Filter stocks with 17 presets & custom formulas" },
  { href: "/gods-eye", label: "Geopolitics", key: "G G", desc: "3D chokepoint globe & route-exposed stock comparison" },
  { href: "/signals", label: "Signals", key: "G I", desc: "Research signals, stops, counter-cases & R:R" },
  { href: "/portfolio", label: "Portfolio", key: "G P", desc: "Paper trading, share sizer & 139-stock bulk scanner" },
  { href: "/ipos", label: "IPOs", key: "G L", desc: "Live India NSE & US SEC S-1 IPO stress lab" },
  { href: "/derivatives", label: "Derivatives", key: "G D", desc: "Live option chains, Greeks, VRP & Max Pain" },
  { href: "/calibration", label: "Calibration", key: "G C", desc: "Ledger integrity, RED speed, PSI drift & IC decay" },
];

const SHORTCUTS: [string, string][] = [
  ["Ctrl+K / ⌘K", "Open quick jump & stock search"],
  ["/", "Open search palette"],
  ["?", "Show keyboard shortcuts"],
  ["R", "Sync live feeds"],
  ["G then O", "Go to Overview"],
  ["G then S", "Go to Screener"],
  ["G then P", "Go to Portfolio & Scanner"],
  ["G then I", "Go to Signals"],
  ["G then G", "Go to Geopolitics"],
  ["G then D", "Go to Derivatives"],
  ["G then C", "Go to Calibration"],
  ["Esc", "Close dialog"],
];

function isTypingTarget(el: EventTarget | null): boolean {
  if (!(el instanceof HTMLElement)) return false;
  const tag = el.tagName.toLowerCase();
  return tag === "input" || tag === "textarea" || tag === "select" || el.isContentEditable;
}

export function CommandPalette({
  open,
  onOpenChange,
  onToast,
  onRefresh,
}: {
  open: boolean;
  onOpenChange: (next: boolean) => void;
  onToast: (msg: string) => void;
  onRefresh: () => void;
}) {
  const router = useRouter();
  const [query, setQuery] = useState("");
  const [activeIdx, setActiveIdx] = useState(0);
  const [stocks, setStocks] = useState<ScanItem[]>([]);
  const [stocksLoaded, setStocksLoaded] = useState(false);
  const [showHelp, setShowHelp] = useState(false);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const gPendingRef = useRef<number>(0);

  // Lazy-load scanned stock list once on first open
  useEffect(() => {
    if (!open || stocksLoaded) return;
    apiGet<{ rows: ScanItem[] }>("/api/scanner/status?limit=200")
      .then((res) => {
        setStocks(res.rows || []);
        setStocksLoaded(true);
      })
      .catch(() => setStocksLoaded(true));
  }, [open, stocksLoaded]);

  useEffect(() => {
    if (open) {
      setQuery("");
      setActiveIdx(0);
      window.setTimeout(() => inputRef.current?.focus(), 10);
    }
  }, [open]);

  // Global keyboard shortcuts (Ctrl+K, /, ?, R, G+<key>, Esc)
  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setShowHelp(false);
        onOpenChange(!open);
        return;
      }
      if (e.key === "Escape") {
        if (showHelp) setShowHelp(false);
        else if (open) onOpenChange(false);
        return;
      }
      if (open || showHelp || isTypingTarget(e.target) || e.ctrlKey || e.metaKey || e.altKey) return;

      const k = e.key.toLowerCase();
      if (k === "/") {
        e.preventDefault();
        onOpenChange(true);
        return;
      }
      if (e.key === "?") {
        e.preventDefault();
        setShowHelp(true);
        return;
      }
      if (k === "r") {
        e.preventDefault();
        onRefresh();
        return;
      }
      const now = Date.now();
      if (k === "g") {
        gPendingRef.current = now;
        return;
      }
      if (now - gPendingRef.current < 900) {
        gPendingRef.current = 0;
        const map: Record<string, string> = {
          o: "/",
          a: "/analyze",
          s: "/screener",
          g: "/gods-eye",
          i: "/signals",
          p: "/portfolio",
          l: "/ipos",
          d: "/derivatives",
          c: "/calibration",
        };
        if (map[k]) {
          e.preventDefault();
          router.push(map[k]);
        }
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, showHelp, onOpenChange, onRefresh, router]);

  const items = useMemo<PaletteItem[]>(() => {
    const trimmed = query.trim();
    const customAction: PaletteItem[] =
      trimmed && /^[A-Za-z0-9.\-^=]{1,20}$/.test(trimmed)
        ? [
            {
              id: "act-analyze-custom",
              group: "Actions",
              title: `Analyze ${trimmed.toUpperCase()}`,
              subtitle: "Master Analysis — full arsenal & single conviction for any ticker",
              badge: "MASTER",
              badgeTone: "bull",
              keywords: trimmed.toLowerCase(),
              run: () => {
                onOpenChange(false);
                router.push(`/analyze?symbol=${encodeURIComponent(trimmed.toUpperCase())}`);
              },
            },
          ]
        : [];
    const actions: PaletteItem[] = [
      ...customAction,
      {
        id: "act-refresh",
        group: "Actions",
        title: "Sync live feeds",
        subtitle: "Refresh quotes, news, shocks & signals",
        badge: "R",
        keywords: "refresh sync reload feeds",
        run: () => onRefresh(),
      },
      {
        id: "act-scan",
        group: "Actions",
        title: "Run bulk universe scan",
        subtitle: "Rate-limit-safe 3-stage scan across all stocks",
        keywords: "scan bulk screener universe",
        run: async () => {
          onToast("Running bulk scan…");
          try {
            const res = await apiPost<{ stage1_passed: number; chunks_rate_limited: number }>("/api/scanner/run");
            onToast(`Scanned ${res.stage1_passed} stocks · 429s: ${res.chunks_rate_limited}`);
            window.dispatchEvent(new Event("bloomlite-refresh"));
          } catch {
            onToast("Bulk scan failed");
          }
        },
      },
      {
        id: "act-alert",
        group: "Actions",
        title: "Send test chart alert",
        subtitle: "Test Discord/SMTP delivery for NVDA",
        keywords: "alert test discord email notification",
        run: async () => {
          onToast("Sending test alert…");
          try {
            const res = await apiPost<{ discord: { status: string }; email: { status: string } }>("/api/alerts/test?symbol=NVDA");
            onToast(`Discord: ${res.discord.status} • Email: ${res.email.status}`);
          } catch {
            onToast("Alert test failed");
          }
        },
      },
      {
        id: "act-help",
        group: "Actions",
        title: "Keyboard shortcuts",
        subtitle: "View quick navigation hotkeys",
        badge: "?",
        keywords: "shortcuts keys help hotkeys",
        run: () => setShowHelp(true),
      },
    ];

    const pages: PaletteItem[] = ROUTES.map((r) => ({
      id: `page-${r.href}`,
      group: "Pages",
      title: r.label,
      subtitle: r.desc,
      badge: r.key,
      keywords: `${r.label} ${r.desc} ${r.href}`,
      run: () => router.push(r.href),
    }));

    const stockItems: PaletteItem[] = stocks.map((s) => ({
      id: `stk-${s.symbol}`,
      group: "Stocks",
      title: s.symbol,
      subtitle: `${s.company_name} · ${s.market} · ${s.price.toLocaleString()}`,
      badge: `${s.change_1d_pct >= 0 ? "+" : ""}${s.change_1d_pct.toFixed(2)}%`,
      badgeTone: s.change_1d_pct >= 0 ? "bull" : "bear",
      keywords: `${s.symbol} ${s.company_name} ${s.market}`,
      run: () => router.push(`/stock/${encodeURIComponent(s.symbol)}`),
    }));

    const term = query.trim().toLowerCase();
    if (!term) return [...actions.slice(0, 3), ...pages, ...stockItems.slice(0, 8)];
    return [...actions, ...pages, ...stockItems]
      .filter((it) => `${it.title} ${it.subtitle ?? ""} ${it.keywords}`.toLowerCase().includes(term))
      .slice(0, 24);
  }, [query, stocks, onRefresh, onToast, router]);

  useEffect(() => {
    setActiveIdx(0);
  }, [query]);

  function executeItem(item: PaletteItem | undefined) {
    if (!item) return;
    onOpenChange(false);
    void item.run();
  }

  return (
    <>
      {open && (
        <div
          className="fixed inset-0 z-50 flex items-start justify-center pt-[12vh] px-4 bg-black/65 backdrop-blur-[2px]"
          role="dialog"
          aria-modal="true"
          aria-label="Quick jump and search"
          onClick={() => onOpenChange(false)}
        >
          <div
            className="w-full max-w-xl rounded-xl border border-[#2a2f3a] bg-[#111317] shadow-2xl overflow-hidden"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center gap-2.5 px-4 py-3 border-b border-[#23272f]">
              <Search className="h-4 w-4 text-[#929ba9] shrink-0" aria-hidden="true" />
              <input
                ref={inputRef}
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "ArrowDown") {
                    e.preventDefault();
                    setActiveIdx((i) => Math.min(items.length - 1, i + 1));
                  } else if (e.key === "ArrowUp") {
                    e.preventDefault();
                    setActiveIdx((i) => Math.max(0, i - 1));
                  } else if (e.key === "Enter") {
                    e.preventDefault();
                    executeItem(items[activeIdx]);
                  }
                }}
                placeholder="Jump to a stock, page, or action…"
                className="flex-1 bg-transparent text-sm text-[#eceef1] placeholder:text-[#646b78] focus:outline-none"
              />
              <kbd className="rounded border border-[#23272f] bg-[#0a0b0d] px-1.5 py-0.5 text-[10px] font-mono text-[#929ba9]">
                ESC
              </kbd>
            </div>

            <div className="max-h-[380px] overflow-y-auto py-1.5">
              {items.length === 0 ? (
                <p className="px-4 py-8 text-center text-xs text-[#929ba9]">No matches for &ldquo;{query}&rdquo;.</p>
              ) : (
                items.map((item, idx) => {
                  const prevGroup = idx > 0 ? items[idx - 1].group : null;
                  const active = idx === activeIdx;
                  return (
                    <div key={item.id}>
                      {item.group !== prevGroup && (
                        <div className="px-4 pt-2 pb-1 text-[10px] font-mono uppercase tracking-wider text-[#646b78]">
                          {item.group}
                        </div>
                      )}
                      <button
                        type="button"
                        onMouseEnter={() => setActiveIdx(idx)}
                        onClick={() => executeItem(item)}
                        className={`w-full px-4 py-2 flex items-center justify-between gap-3 text-left transition-colors cursor-pointer ${
                          active ? "bg-[#1e222a]" : "hover:bg-[#171a20]"
                        }`}
                      >
                        <div className="flex items-center gap-2.5 min-w-0">
                          {item.id === "act-refresh" && <RefreshCw className="h-3.5 w-3.5 text-[#9aa1ac] shrink-0" aria-hidden="true" />}
                          {item.id === "act-scan" && <Play className="h-3.5 w-3.5 text-[#9aa1ac] shrink-0" aria-hidden="true" />}
                          {item.id === "act-alert" && <Bell className="h-3.5 w-3.5 text-[#9aa1ac] shrink-0" aria-hidden="true" />}
                          {item.id === "act-help" && <Keyboard className="h-3.5 w-3.5 text-[#9aa1ac] shrink-0" aria-hidden="true" />}
                          {item.group === "Pages" && <ArrowRight className="h-3.5 w-3.5 text-[#646b78] shrink-0" aria-hidden="true" />}
                          <div className="min-w-0">
                            <div className={`text-[12.5px] font-medium truncate ${item.group === "Stocks" ? "font-mono text-[#eceef1]" : "text-[#eceef1]"}`}>
                              {item.title}
                            </div>
                            {item.subtitle && <div className="text-[11px] text-[#929ba9] truncate">{item.subtitle}</div>}
                          </div>
                        </div>
                        {item.badge && (
                          <span
                            className={`shrink-0 rounded px-1.5 py-0.5 text-[10px] font-mono tabular-nums ${
                              item.badgeTone === "bull"
                                ? "text-[#10b981] bg-[#10b981]/10"
                                : item.badgeTone === "bear"
                                ? "text-[#f87171] bg-[#e5484d]/10"
                                : "border border-[#23272f] bg-[#0a0b0d] text-[#929ba9]"
                            }`}
                          >
                            {item.badge}
                          </span>
                        )}
                      </button>
                    </div>
                  );
                })
              )}
            </div>

            <div className="px-4 py-2 border-t border-[#1c2027] bg-[#0e1014] flex items-center justify-between text-[10.5px] text-[#646b78] font-mono">
              <span className="inline-flex items-center gap-1.5">
                <Command className="h-3 w-3" aria-hidden="true" />↑↓ navigate · ↵ open
              </span>
              <span>{stocks.length} scanned stocks indexed</span>
            </div>
          </div>
        </div>
      )}

      {showHelp && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/65 backdrop-blur-[2px]"
          role="dialog"
          aria-modal="true"
          aria-label="Keyboard shortcuts"
          onClick={() => setShowHelp(false)}
        >
          <div
            className="w-full max-w-sm rounded-xl border border-[#2a2f3a] bg-[#111317] p-5 space-y-3 shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between pb-2 border-b border-[#23272f]">
              <h2 className="text-sm font-semibold text-[#eceef1]">Keyboard Shortcuts</h2>
              <button
                type="button"
                aria-label="Close shortcuts"
                onClick={() => setShowHelp(false)}
                className="text-[#929ba9] hover:text-[#eceef1] cursor-pointer"
              >
                <X className="h-4 w-4" aria-hidden="true" />
              </button>
            </div>
            <div className="space-y-1.5 text-xs">
              {SHORTCUTS.map(([keys, desc]) => (
                <div key={keys} className="flex items-center justify-between gap-3">
                  <span className="text-[#9aa1ac]">{desc}</span>
                  <kbd className="rounded border border-[#23272f] bg-[#0a0b0d] px-1.5 py-0.5 text-[10px] font-mono text-[#eceef1] shrink-0">
                    {keys}
                  </kbd>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}
    </>
  );
}
