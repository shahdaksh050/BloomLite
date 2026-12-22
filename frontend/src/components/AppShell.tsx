"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import { Bell, RefreshCw, ShieldCheck } from "lucide-react";
import { WS_BASE, apiPost } from "@/lib/api";

const NAV_ITEMS = [
  { href: "/", label: "Overview" },
  { href: "/screener", label: "Screener" },
  { href: "/gods-eye", label: "Geopolitics" },
  { href: "/signals", label: "Signals" },
  { href: "/ipos", label: "IPOs" },
  { href: "/derivatives", label: "Derivatives" },
  { href: "/calibration", label: "Calibration" },
];

export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const [wsOk, setWsOk] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [toast, setToast] = useState("");

  useEffect(() => {
    let ws: WebSocket | undefined;
    let retry: number | undefined;
    let closed = false;
    const refresh = () => window.dispatchEvent(new Event("bloomlite-refresh"));
    function reconnect() {
      if (closed) return;
      setWsOk(false);
      retry = window.setTimeout(connect, 5000);
    }
    function connect() {
      try {
        ws = new WebSocket(WS_BASE);
        ws.onopen = () => {
          if (closed) return;
          setWsOk(true);
          if (retry !== undefined) refresh();
        };
        ws.onmessage = ({ data }) => {
          const message = JSON.parse(data);
          if (message.type === "refresh") refresh();
          if (message.type === "shock") {
            setToast(message.data.eli10_explanation);
            window.setTimeout(() => setToast(""), 8000);
          }
        };
        ws.onclose = reconnect;
      } catch {
        reconnect();
      }
    }
    connect();
    const poll = window.setInterval(() => {
      if (ws?.readyState !== WebSocket.OPEN) refresh();
    }, 30000);
    return () => {
      closed = true;
      window.clearInterval(poll);
      window.clearTimeout(retry);
      ws?.close();
    };
  }, []);

  async function handleRefresh() {
    setRefreshing(true);
    try {
      await apiPost("/api/refresh");
      setToast("Feeds synchronized");
      window.dispatchEvent(new Event("bloomlite-refresh"));
      setTimeout(() => setToast(""), 3000);
    } catch {
      setToast("Backend offline");
      setTimeout(() => setToast(""), 3000);
    } finally {
      setRefreshing(false);
    }
  }

  async function handleAlertTest() {
    setToast("Sending test chart alert...");
    try {
      const res = await apiPost<{ discord: { status: string }; email: { status: string } }>(
        "/api/alerts/test?symbol=NVDA"
      );
      setToast(`Discord: ${res.discord.status}  •  Email: ${res.email.status}`);
    } catch {
      setToast("Alert test failed");
    }
    setTimeout(() => setToast(""), 3500);
  }

  return (
    <div className="min-h-screen flex flex-col bg-[#0a0b0d]">
      {/* Single clean flat institutional top bar (52px) */}
      <header className="sticky top-0 z-40 h-[52px] border-b border-[#23272f] bg-[#0a0b0d]/95 backdrop-blur-md">
        <div className="max-w-[1440px] h-full mx-auto px-4 md:px-6 flex items-center justify-between gap-4">
          <div className="flex items-center gap-8 min-w-0">
            <Link
              href="/"
              className="flex items-center gap-2 shrink-0 text-[#eceef1] focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-[#eceef1]/40 rounded"
            >
              <img src="/mark.svg" alt="" width={18} height={18} />
              <span className="text-[14px] font-semibold tracking-tight">BloomLite</span>
            </Link>

            <nav aria-label="Primary navigation" className="hidden lg:flex items-center gap-1 h-[52px]">
              {NAV_ITEMS.map((item) => {
                const active = pathname === item.href || (item.href !== "/" && pathname.startsWith(item.href));
                return (
                  <Link
                    key={item.href}
                    href={item.href}
                    className={`relative h-full px-3 inline-flex items-center text-[13px] transition-colors cursor-pointer ${
                      active ? "text-[#eceef1] font-medium" : "text-[#8e96a3] hover:text-[#eceef1]"
                    }`}
                  >
                    {item.label}
                    {active && <span className="absolute bottom-0 left-3 right-3 h-[2px] bg-[#eceef1]" />}
                  </Link>
                );
              })}
            </nav>
          </div>

          <div className="flex items-center gap-2 shrink-0">
            <span
              className="hidden sm:inline-flex items-center gap-1.5 px-2 py-1 text-[11px] font-mono text-[#9aa1ac]"
              title={wsOk ? "WebSocket connected" : "HTTP polling fallback"}
            >
              <span className={`h-1.5 w-1.5 rounded-full ${wsOk ? "bg-[#10b981]" : "bg-[#eab308]"}`} />
              {wsOk ? "WS" : "POLL"}
            </span>

            <button
              onClick={handleRefresh}
              disabled={refreshing}
              aria-label="Sync feeds"
              title="Sync feeds"
              className="h-8 w-8 rounded-md border border-[#23272f] bg-[#111317] hover:bg-[#171a20] text-[#9aa1ac] hover:text-[#eceef1] flex items-center justify-center transition-colors cursor-pointer disabled:opacity-50"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? "animate-spin" : ""}`} />
            </button>

            <button
              aria-label="Test Alert"
              onClick={handleAlertTest}
              className="h-8 inline-flex items-center gap-1.5 rounded-md bg-[#eceef1] hover:bg-white text-[#0a0b0d] px-3 text-[12px] font-semibold transition-colors cursor-pointer"
            >
              <Bell className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">Test Alert</span>
            </button>
          </div>
        </div>
      </header>

      {/* Mobile horizontal nav strip */}
      <nav className="lg:hidden flex items-center gap-1 overflow-x-auto px-4 py-2 border-b border-[#23272f] bg-[#111317] text-xs">
        {NAV_ITEMS.map((item) => {
          const active = pathname === item.href || (item.href !== "/" && pathname.startsWith(item.href));
          return (
            <Link
              key={item.href}
              href={item.href}
              className={`shrink-0 px-2.5 py-1 rounded ${
                active ? "bg-[#eceef1] text-[#0a0b0d] font-medium" : "text-[#9aa1ac]"
              }`}
            >
              {item.label}
            </Link>
          );
        })}
      </nav>

      {toast && (
        <div role="status" className="fixed bottom-4 right-4 max-w-[90vw] z-50 rounded-md border border-[#323844] bg-[#171a20] px-3.5 py-2 text-xs text-[#eceef1] shadow-xl">
          {toast}
        </div>
      )}

      <main className="flex-1 w-full max-w-[1440px] mx-auto px-4 md:px-6 py-5">
        {children}
      </main>

      <footer className="max-w-[1440px] w-full mx-auto px-4 md:px-6 py-4 border-t border-[#1b1f26] flex flex-wrap items-center justify-between gap-2 text-[11px] text-[#929ba9]">
        <span className="inline-flex items-center gap-1.5">
          <ShieldCheck className="h-3.5 w-3.5 text-[#10b981]" />
          Personal Research Signal — Not SEBI/SEC Registered Advice
        </span>
        <span className="font-mono">v0.4</span>
      </footer>
    </div>
  );
}
