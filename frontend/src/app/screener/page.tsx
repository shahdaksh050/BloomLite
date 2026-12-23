"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import {
  ArrowUpDown,
  Bookmark,
  CheckCircle2,
  Download,
  HelpCircle,
  LayoutGrid,
  Save,
  Search,
  Sparkles,
  Star,
  Table2,
  Trash2,
  AlertTriangle,
  X,
  Grid2x2,
  ScatterChart as ScatterIcon,
  ShieldAlert,
} from "lucide-react";
import {
  API_BASE,
  apiDelete,
  apiGet,
  apiPost,
  type SavedScreen,
  type ScreenerPreset,
  type ScreenerRow,
} from "@/lib/api";
import { SignalPill } from "@/components/Badges";
import { ScreenerScatter, SectorHeatmap, SnowflakeRadar, Sparkline } from "@/components/ScreenerCharts";

type ViewMode = "table" | "cards" | "heatmap" | "scatter";
type TableTab = "simple" | "technical" | "fundamental" | "options" | "world";

interface ScreenerResponse {
  total_universe: number;
  matched_count: number;
  effective_query: string;
  plain_english_summary: string;
  query_error: string | null;
  regime: string;
  middle_east_risk_score: number;
  rows: ScreenerRow[];
}

const STARTER_QUERIES = [
  "rsi <= 35",
  "roe >= 16 AND de <= 0.5",
  "oil_beta >= 0.4",
  "squeeze = true",
  "minervini >= 6",
  "pcr >= 1.05",
];

function fmtNum(v: number | null | undefined, suffix = "", digits = 1): string {
  if (v == null || Number.isNaN(v)) return "—";
  return `${v.toFixed(digits)}${suffix}`;
}

function fmtSigned(v: number | null | undefined, suffix = "%", digits = 2): string {
  if (v == null || Number.isNaN(v)) return "—";
  return `${v >= 0 ? "+" : ""}${v.toFixed(digits)}${suffix}`;
}

function TipHeader({
  label,
  tip,
  col,
  sortBy,
  onSort,
  align = "right",
}: {
  label: string;
  tip: string;
  col: string;
  sortBy: string;
  onSort: (col: string) => void;
  align?: "left" | "right";
}) {
  return (
    <th className={`px-2.5 py-2.5 font-medium whitespace-nowrap ${align === "left" ? "text-left" : "text-right"}`}>
      <button
        onClick={() => onSort(col)}
        title={tip}
        className={`inline-flex items-center gap-1 cursor-pointer hover:text-[#eceef1] transition-colors ${
          sortBy === col ? "text-[#eceef1]" : "text-[#929ba9]"
        }`}
      >
        {label}
        <ArrowUpDown className="h-2.5 w-2.5 opacity-60" />
      </button>
    </th>
  );
}

export default function ScreenerPage() {
  const [presets, setPresets] = useState<ScreenerPreset[]>([]);
  const [glossary, setGlossary] = useState<{ field: string; label: string; group: string; tip: string }[]>([]);
  const [saved, setSaved] = useState<SavedScreen[]>([]);
  const [res, setRes] = useState<ScreenerResponse | null>(null);
  const requestId = useRef(0);
  const [loadError, setLoadError] = useState("");
  const [loading, setLoading] = useState(true);

  const [market, setMarket] = useState("ALL");
  const [preset, setPreset] = useState<string>("");
  const [presetGroup, setPresetGroup] = useState<string>("ALL");
  const [queryInput, setQueryInput] = useState("");
  const [appliedQuery, setAppliedQuery] = useState("");
  const [search, setSearch] = useState("");
  const [hideUnverified, setHideUnverified] = useState(false);
  const [watchlistOnly, setWatchlistOnly] = useState(false);
  const [sortBy, setSortBy] = useState("conviction");
  const [sortDir, setSortDir] = useState<"asc" | "desc">("desc");

  const [view, setView] = useState<ViewMode>("table");
  const [tab, setTab] = useState<TableTab>("simple");
  const [heatMetric, setHeatMetric] = useState<"perf_1d_pct" | "perf_1m_pct" | "tech_score" | "oil_beta">("perf_1d_pct");
  const [scatterX, setScatterX] = useState("rsi_14");
  const [scatterY, setScatterY] = useState("perf_1m_pct");

  const [selected, setSelected] = useState<ScreenerRow | null>(null);
  const [compareRows, setCompareRows] = useState<ScreenerRow[]>([]);
  const compareIds = compareRows.map((row) => row.symbol);
  const [showCompare, setShowCompare] = useState(false);
  const [showSaveBox, setShowSaveBox] = useState(false);
  const [saveName, setSaveName] = useState("");
  const [showGlossary, setShowGlossary] = useState(false);

  async function loadMeta() {
    try {
      const [pRes, sRes] = await Promise.all([
        apiGet<{ presets: ScreenerPreset[]; glossary: typeof glossary }>("/api/screener/presets"),
        apiGet<SavedScreen[]>("/api/screener/saved"),
      ]);
      setPresets(pRes.presets);
      setGlossary(pRes.glossary);
      setSaved(sRes);
    } catch {
      setLoadError("Could not load saved scans and presets.");
    }
  }

  function scanParams() {
    const params = new URLSearchParams({
      market,
      sort_by: sortBy,
      sort_dir: sortDir,
      hide_unverified: String(hideUnverified),
      watchlist_only: String(watchlistOnly),
    });
    if (preset) params.set("preset", preset);
    if (appliedQuery.trim()) params.set("q", appliedQuery.trim());
    if (search.trim()) params.set("search", search.trim());
    return params;
  }

  async function loadData() {
    const id = ++requestId.current;
    setLoading(true);
    try {
      const out = await apiGet<ScreenerResponse>(`/api/screener?${scanParams()}`);
      if (requestId.current !== id) return;
      setRes(out);
      setCompareRows((previous) => previous.map((item) =>
        out.rows.find((row) => row.symbol === item.symbol) ?? item
      ));
      setSelected((current) => out.rows.find((row) => row.symbol === current?.symbol) ?? null);
      setLoadError("");
    } catch {
      if (requestId.current !== id) return;
      setRes(null);
      setSelected(null);
      setLoadError("Screener unavailable. Retrying…");
    } finally {
      if (requestId.current === id) setLoading(false);
    }
  }

  useEffect(() => {
    loadMeta();
  }, []);

  useEffect(() => {
    loadData();
    window.addEventListener("bloomlite-refresh", loadData);
    return () => {
      requestId.current++;
      window.removeEventListener("bloomlite-refresh", loadData);
    };
  }, [market, preset, appliedQuery, search, hideUnverified, watchlistOnly, sortBy, sortDir]);

  function handleSort(col: string) {
    if (sortBy === col) {
      setSortDir((d) => (d === "desc" ? "asc" : "desc"));
    } else {
      setSortBy(col);
      setSortDir("desc");
    }
  }

  async function toggleWatch(row: ScreenerRow, e: React.MouseEvent) {
    e.stopPropagation();
    try {
      const path = `/api/watchlist/${encodeURIComponent(row.symbol)}`;
      if (row.in_watchlist) await apiDelete(path);
      else await apiPost(path);
      window.dispatchEvent(new Event("bloomlite-refresh"));
    } catch {
      setLoadError("Could not update watchlist.");
    }
  }

  function toggleCompare(row: ScreenerRow, e: React.MouseEvent) {
    e.stopPropagation();
    setCompareRows((prev) => {
      if (prev.some((item) => item.symbol === row.symbol)) return prev.filter((item) => item.symbol !== row.symbol);
      return prev.length < 4 ? [...prev, row] : prev;
    });
  }

  async function handleSaveScreen() {
    if (!saveName.trim() || loading || res?.query_error) return;
    try {
      await apiPost("/api/screener/saved", {
        name: saveName.trim(),
        query: res?.effective_query || appliedQuery,
        market,
        filters: { search, hideUnverified, watchlistOnly, sortBy, sortDir },
      });
      setSaveName("");
      setShowSaveBox(false);
      loadMeta();
    } catch {
      setLoadError("Could not save scan.");
    }
  }

  async function handleDeleteSaved(id: string) {
    try {
      await apiDelete(`/api/screener/saved/${encodeURIComponent(id)}`);
      loadMeta();
    } catch {
      setLoadError("Could not delete scan.");
    }
  }

  function handleExportCsv() {
    const params = scanParams();
    window.open(`${API_BASE}/api/screener/export.csv?${params.toString()}`, "_blank");
  }

  const visiblePresets = presets.filter((p) => presetGroup === "ALL" || p.group === presetGroup);
  const rows = res?.rows || [];

  return (
    <div className="space-y-4 pb-16">
      {loadError && <p role="alert" className="text-xs text-[#eab308]">{loadError}</p>}
      {/* Top header */}
      <div className="flex flex-wrap items-end justify-between gap-3 pb-3 border-b border-[#1c2027]">
        <div>
          <h1 className="text-lg font-semibold text-[#eceef1]">Stock, F&amp;O &amp; World-Event Screener</h1>
          <p className="text-xs text-[#9aa1ac]">
            Options · SYNTHETIC_FIXTURE · Filter with a rule like <code className="font-mono text-[#eceef1]">rsi &lt; 35 AND roe &gt; 15</code>. Click any row for an easy explanation.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            onClick={() => setShowGlossary((g) => !g)}
            className="inline-flex items-center gap-1.5 rounded-md border border-[#23272f] bg-[#111317] hover:bg-[#171a20] px-2.5 py-1.5 text-xs text-[#9aa1ac] hover:text-[#eceef1] cursor-pointer"
          >
            <HelpCircle className="h-3.5 w-3.5" /> Glossary
          </button>
          <button
            onClick={() => setShowSaveBox((s) => !s)}
            className="inline-flex items-center gap-1.5 rounded-md border border-[#23272f] bg-[#111317] hover:bg-[#171a20] px-2.5 py-1.5 text-xs text-[#eceef1] cursor-pointer"
          >
            <Save className="h-3.5 w-3.5" /> Save Scan
          </button>
          <button
            onClick={handleExportCsv}
            className="inline-flex items-center gap-1.5 rounded-md border border-[#23272f] bg-[#111317] hover:bg-[#171a20] px-2.5 py-1.5 text-xs text-[#eceef1] cursor-pointer"
          >
            <Download className="h-3.5 w-3.5" /> CSV
          </button>
        </div>
      </div>

      {/* Inline glossary cheat-sheet */}
      {showGlossary && (
        <div className="terminal-panel p-4 space-y-2">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-[#eceef1]">Plain-English Metric Guide (No Jargon!)</span>
            <button onClick={() => setShowGlossary(false)} className="text-[#929ba9] hover:text-white cursor-pointer" aria-label="Close glossary">
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2.5 text-xs">
            {glossary.map((g) => (
              <div key={g.field} className="rounded border border-[#1d2129] bg-[#0a0b0d] p-2.5">
                <div className="flex items-center justify-between">
                  <span className="font-medium text-[#eceef1]">{g.label}</span>
                  <code className="text-[10px] font-mono text-[#929ba9]">{g.field}</code>
                </div>
                <p className="text-[11px] text-[#9aa1ac] mt-1 leading-relaxed">{g.tip}</p>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Save screen mini modal */}
      {showSaveBox && (
        <div className="terminal-panel p-3 flex flex-wrap items-center gap-2">
          <input
            value={saveName}
            onChange={(e) => setSaveName(e.target.value)}
            aria-label="Scan name"
            placeholder="Name this screen (e.g. Safe India Oil Plays)"
            className="flex-1 min-w-[200px] rounded border border-[#2a2f3a] bg-[#0a0b0d] px-3 py-1.5 text-xs text-[#eceef1] focus:outline-none focus:border-[#525b6d]"
          />
          <button
            disabled={!saveName.trim() || loading || Boolean(res?.query_error)}
            onClick={handleSaveScreen}
            className="rounded bg-[#eceef1] text-[#0a0b0d] px-3 py-1.5 text-xs font-semibold cursor-pointer"
          >
            Save
          </button>
          <button
            onClick={() => setShowSaveBox(false)}
            className="rounded border border-[#23272f] px-3 py-1.5 text-xs text-[#9aa1ac] cursor-pointer"
          >
            Cancel
          </button>
        </div>
      )}

      {/* Saved user screens strip */}
      {saved.length > 0 && (
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <span className="inline-flex items-center gap-1 text-[10.5px] font-mono uppercase text-[#929ba9]">
            <Bookmark className="h-3 w-3" /> My Scans:
          </span>
          {saved.map((sc) => (
            <div key={sc.screen_id} className="inline-flex items-center rounded border border-[#23272f] bg-[#111317]">
              <button
                onClick={() => {
                  setMarket(sc.market || "ALL");
                  setSearch(sc.filters?.search ?? "");
                  setHideUnverified(sc.filters?.hideUnverified ?? false);
                  setWatchlistOnly(sc.filters?.watchlistOnly ?? false);
                  setSortBy(sc.filters?.sortBy ?? "conviction");
                  setSortDir(sc.filters?.sortDir ?? "desc");
                  setPreset("");
                  setQueryInput(sc.query);
                  setAppliedQuery(sc.query);
                }}
                className="px-2.5 py-1 text-[11.5px] text-[#eceef1] hover:bg-[#171a20] cursor-pointer"
              >
                {sc.name}
              </button>
              <button
                onClick={() => handleDeleteSaved(sc.screen_id)}
                aria-label={`Delete ${sc.name}`}
                className="px-1.5 py-1 text-[#929ba9] hover:text-[#f87171] border-l border-[#23272f] cursor-pointer"
              >
                <Trash2 className="h-3 w-3" />
              </button>
            </div>
          ))}
        </div>
      )}

      {/* 1-Click Strategy Presets */}
      <section className="terminal-panel p-3.5 space-y-2.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-1.5 text-xs">
            <Sparkles className="h-3.5 w-3.5 text-[#9aa1ac]" />
            <span className="font-medium text-[#eceef1]">One-Click Ideas</span>
            <div className="inline-flex flex-wrap gap-1">
              {["ALL", "MOMENTUM", "QUALITY", "OPTIONS", "WORLD"].map((g) => (
                <button
                  key={g}
                  onClick={() => setPresetGroup(g)}
                  className={`rounded px-2 py-0.5 text-[10.5px] cursor-pointer ${
                    presetGroup === g ? "bg-[#23272f] text-[#eceef1]" : "text-[#929ba9] hover:text-[#9aa1ac]"
                  }`}
                >
                  {g === "ALL" ? "All" : g.charAt(0) + g.slice(1).toLowerCase()}
                </button>
              ))}
            </div>
          </div>

          {preset && (
            <button
              onClick={() => setPreset("")}
              className="text-[11px] text-[#9aa1ac] hover:text-[#eceef1] cursor-pointer"
            >
              Clear preset ×
            </button>
          )}
        </div>

        <div className="flex flex-wrap gap-1.5">
          {visiblePresets.map((p) => {
            const active = preset === p.preset_id;
            return (
              <button
                key={p.preset_id}
                onClick={() => setPreset(active ? "" : p.preset_id)}
                title={p.eli10}
                className={`inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1.5 text-[11.5px] transition-colors cursor-pointer ${
                  active
                    ? "bg-[#eceef1] text-[#0a0b0d] border-[#eceef1] font-medium"
                    : "bg-[#171a20] text-[#eceef1] border-[#23272f] hover:border-[#404856]"
                }`}
              >
                {p.name}
                <span className={`font-mono text-[10px] tabular-nums ${active ? "text-[#0a0b0d]/70" : "text-[#929ba9]"}`}>
                  {p.match_count}
                </span>
              </button>
            );
          })}
        </div>
      </section>

      {/* Formula Bar + Search + Filters */}
      <section className="terminal-panel p-3.5 space-y-2.5">
        <div className="flex flex-wrap gap-2 items-center">
          <div className="relative flex-1 min-w-[240px]">
            <Search className="h-3.5 w-3.5 text-[#929ba9] absolute left-3 top-1/2 -translate-y-1/2" />
            <input
              value={queryInput}
              onChange={(e) => setQueryInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") setAppliedQuery(queryInput);
              }}
              aria-label="Formula query"
              placeholder="Formula query: e.g. pe < 25 AND roe > 15 AND rsi < 60"
              className="w-full rounded-md border border-[#2a2f3a] bg-[#0a0b0d] pl-8 pr-3 py-1.5 text-xs font-mono text-[#eceef1] placeholder:text-[#929ba9] focus:outline-none focus:border-[#525b6d]"
            />
          </div>
          <button
            onClick={() => setAppliedQuery(queryInput)}
            className="rounded-md bg-[#eceef1] hover:bg-white text-[#0a0b0d] px-3.5 py-1.5 text-xs font-semibold cursor-pointer"
          >
            Run
          </button>
          {(appliedQuery || queryInput) && (
            <button
              onClick={() => {
                setQueryInput("");
                setAppliedQuery("");
              }}
              className="rounded-md border border-[#23272f] px-2.5 py-1.5 text-xs text-[#9aa1ac] hover:text-white cursor-pointer"
            >
              Reset
            </button>
          )}

          <div className="inline-flex rounded-md border border-[#23272f] bg-[#0a0b0d] p-0.5 text-[11px]">
            {["ALL", "IN", "US", "GLOBAL"].map((m) => (
              <button
                key={m}
                onClick={() => setMarket(m)}
                className={`px-2.5 py-1 rounded-sm cursor-pointer ${
                  market === m ? "bg-[#23272f] text-[#eceef1] font-medium" : "text-[#929ba9] hover:text-[#9aa1ac]"
                }`}
              >
                {m}
              </button>
            ))}
          </div>

          <input
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            aria-label="Find ticker"
            placeholder="Find ticker..."
            className="w-32 rounded-md border border-[#23272f] bg-[#0a0b0d] px-2.5 py-1.5 text-xs text-[#eceef1] placeholder:text-[#929ba9] focus:outline-none focus:border-[#525b6d]"
          />

          <button
            onClick={() => setWatchlistOnly((w) => !w)}
            className={`inline-flex items-center gap-1 rounded-md border px-2.5 py-1.5 text-xs cursor-pointer ${
              watchlistOnly ? "border-[#eab308]/40 bg-[#eab308]/10 text-[#fde047]" : "border-[#23272f] text-[#9aa1ac]"
            }`}
          >
            <Star className="h-3 w-3" /> Starred
          </button>

          <button
            onClick={() => setHideUnverified((h) => !h)}
            className={`inline-flex items-center gap-1 rounded-md border px-2.5 py-1.5 text-xs cursor-pointer ${
              hideUnverified ? "border-[#10b981]/35 bg-[#10b981]/10 text-[#6ee7b7]" : "border-[#23272f] text-[#9aa1ac]"
            }`}
          >
            Verified only
          </button>
        </div>

        {/* Starter formula chips + live plain-English summary */}
        <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="text-[#929ba9]">Try:</span>
            {STARTER_QUERIES.map((sq) => (
              <button
                key={sq}
                onClick={() => {
                  setPreset("");
                  setQueryInput(sq);
                  setAppliedQuery(sq);
                }}
                className="rounded border border-[#23272f] bg-[#0a0b0d] px-2 py-0.5 font-mono text-[10px] text-[#9aa1ac] hover:text-[#eceef1] hover:border-[#404856] cursor-pointer"
              >
                {sq}
              </button>
            ))}
          </div>

          <span className="font-mono text-[#eceef1] tabular-nums">
            {loading ? "Scanning..." : `${res?.matched_count ?? 0} / ${res?.total_universe ?? 0} stocks match`}
          </span>
        </div>

        {res?.query_error ? (
          <div className="rounded border border-[#e5484d]/35 bg-[#e5484d]/10 px-3 py-1.5 text-xs text-[#fca5a5]">
            Query error: {res.query_error}
          </div>
        ) : (
          res?.plain_english_summary && (
            <div className="text-[11.5px] text-[#9aa1ac]">
              {res.plain_english_summary}
            </div>
          )
        )}
      </section>

      {/* View mode & column set toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="inline-flex rounded-md border border-[#23272f] bg-[#111317] p-0.5 text-xs">
          {(
            [
              ["table", "Table", Table2],
              ["cards", "Easy Cards", LayoutGrid],
              ["heatmap", "Heatmap", Grid2x2],
              ["scatter", "Scatter", ScatterIcon],
            ] as const
          ).map(([id, label, Icon]) => (
            <button
              key={id}
              onClick={() => setView(id)}
              className={`inline-flex items-center gap-1.5 rounded-sm px-2.5 py-1 cursor-pointer ${
                view === id ? "bg-[#23272f] text-[#eceef1] font-medium" : "text-[#929ba9] hover:text-[#9aa1ac]"
              }`}
            >
              <Icon className="h-3.5 w-3.5" /> {label}
            </button>
          ))}
        </div>

        {view === "table" && (
          <div className="inline-flex rounded-md border border-[#23272f] bg-[#111317] p-0.5 text-xs">
            {(
              [
                ["simple", "Simple"],
                ["technical", "Technicals"],
                ["fundamental", "Fundamentals"],
                ["options", "Options / F&O"],
                ["world", "World Impact"],
              ] as const
            ).map(([id, label]) => (
              <button
                key={id}
                onClick={() => setTab(id)}
                className={`rounded-sm px-2.5 py-1 cursor-pointer ${
                  tab === id ? "bg-[#eceef1] text-[#0a0b0d] font-medium" : "text-[#9aa1ac] hover:text-[#eceef1]"
                }`}
              >
                {label}
              </button>
            ))}
          </div>
        )}

        {view === "heatmap" && (
          <div className="inline-flex rounded-md border border-[#23272f] bg-[#111317] p-0.5 text-xs">
            {(
              [
                ["perf_1d_pct", "1D %"],
                ["perf_1m_pct", "1M %"],
                ["tech_score", "Tech Score"],
                ["oil_beta", "Oil Beta"],
              ] as const
            ).map(([id, label]) => (
              <button
                key={id}
                onClick={() => setHeatMetric(id)}
                className={`rounded-sm px-2.5 py-1 cursor-pointer ${
                  heatMetric === id ? "bg-[#eceef1] text-[#0a0b0d] font-medium" : "text-[#9aa1ac]"
                }`}
              >
                {label}
              </button>
            ))}
          </div>
        )}

        {view === "scatter" && (
          <div className="flex items-center gap-2 text-xs">
            <select
              value={scatterX}
              onChange={(e) => setScatterX(e.target.value)}
              aria-label="Scatter X axis"
              className="rounded border border-[#23272f] bg-[#111317] px-2 py-1 text-xs text-[#eceef1]"
            >
              <option value="rsi_14">X: RSI (14)</option>
              <option value="pe_ttm">X: P/E</option>
              <option value="oil_beta">X: Oil Beta</option>
              <option value="rvol">X: Relative Vol</option>
              <option value="quality_score">X: Quality</option>
            </select>
            <select
              value={scatterY}
              onChange={(e) => setScatterY(e.target.value)}
              aria-label="Scatter Y axis"
              className="rounded border border-[#23272f] bg-[#111317] px-2 py-1 text-xs text-[#eceef1]"
            >
              <option value="perf_1m_pct">Y: 1M %</option>
              <option value="perf_1d_pct">Y: 1D %</option>
              <option value="roe_pct">Y: ROE %</option>
              <option value="conviction">Y: Conviction</option>
            </select>
          </div>
        )}
      </div>

      {/* Main content area */}
      {rows.length === 0 && !loading ? (
        <div className="terminal-panel p-10 text-center space-y-2">
          <div className="text-sm font-medium text-[#eceef1]">No stocks match these filters</div>
          <p className="text-xs text-[#9aa1ac]">Try clearing a preset or loosening your formula thresholds.</p>
        </div>
      ) : view === "heatmap" ? (
        <SectorHeatmap rows={rows} metric={heatMetric} onSelect={setSelected} />
      ) : view === "scatter" ? (
        <ScreenerScatter rows={rows} xKey={scatterX} yKey={scatterY} onSelect={setSelected} />
      ) : view === "cards" ? (
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-3">
          {rows.map((r) => {
            const pos = r.perf_1d_pct >= 0;
            return (
              <div
                key={r.symbol}
                onClick={() => setSelected(r)}
                className="terminal-panel p-4 space-y-3 hover:border-[#3c4452] transition-colors cursor-pointer"
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <div className="flex items-center gap-2">
                      <span className="font-mono font-semibold text-sm text-[#eceef1]">{r.symbol}</span>
                      <span className="text-[10px] font-mono text-[#929ba9]">{r.market}</span>
                      {r.has_active_shock && (
                        <span className="rounded bg-[#eab308]/15 text-[#fde047] px-1.5 py-0.5 text-[9.5px] font-mono">SHOCK</span>
                      )}
                    </div>
                    <div className="text-xs text-[#9aa1ac] truncate">{r.name}</div>
                    <div className="text-[10px] font-mono text-[#9aa1ac]">{r.freshness_label} · {r.data_status}</div>
                  </div>
                  <div className="text-right tabular-nums shrink-0">
                    <div className="font-mono text-sm font-semibold text-[#eceef1]">{r.price.toLocaleString()}</div>
                    <div className={`font-mono text-[11px] ${pos ? "text-[#10b981]" : "text-[#f87171]"}`}>
                      {fmtSigned(r.perf_1d_pct)}
                    </div>
                  </div>
                </div>

                <div className="flex items-center justify-between gap-3">
                  <Sparkline points={r.sparkline_20d} positive={pos} />
                  <SignalPill signal={{ action: r.signal_action, conviction: r.conviction }} />
                </div>

                {/* Traffic light dots */}
                <div className="flex flex-wrap gap-1.5">
                  {r.checks.slice(0, 4).map((c) => (
                    <span
                      key={c.label}
                      className={`inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-[10px] ${
                        c.status === "PASS"
                          ? "border-[#10b981]/30 text-[#6ee7b7] bg-[#10b981]/[0.06]"
                          : c.status === "FLAG"
                          ? "border-[#e5484d]/30 text-[#fca5a5] bg-[#e5484d]/[0.06]"
                          : "border-[#23272f] text-[#9aa1ac] bg-[#171a20]"
                      }`}
                    >
                      {c.label}: {c.detail}
                    </span>
                  ))}
                </div>

                <div className="text-[11px] text-[#9aa1ac] border-t border-[#1c2027] pt-2">
                  {(r.matched_reasons || [])[0] || r.sector_name}
                </div>
              </div>
            );
          })}
        </div>
      ) : (
        <div className="terminal-panel overflow-x-auto">
          <table className="w-full text-[12px] tabular-nums">
            <thead className="text-[10.5px] uppercase tracking-wider border-b border-[#23272f] bg-[#0e1014]">
              <tr>
                <th className="px-3 py-2.5 w-12 text-left text-[#929ba9]">Pin</th>
                <TipHeader label="Symbol" tip="Click any row to open the full explanation drawer." col="symbol" sortBy={sortBy} onSort={handleSort} align="left" />
                <TipHeader label="Price" tip="Latest fetched quote." col="price" sortBy={sortBy} onSort={handleSort} />
                <TipHeader label="1D %" tip="1-day percentage price move." col="perf_1d_pct" sortBy={sortBy} onSort={handleSort} />
                <th className="px-2.5 py-2.5 text-center font-medium text-[#929ba9] hidden md:table-cell">20D</th>

                {tab === "simple" && (
                  <>
                    <TipHeader label="RVOL" tip="Today's volume vs 20-day normal average." col="rvol" sortBy={sortBy} onSort={handleSort} />
                    <TipHeader label="Health" tip="Composite quality & balance-sheet score (0-100)." col="quality_score" sortBy={sortBy} onSort={handleSort} />
                    <TipHeader label="Trend" tip="Technical rating (-100 bearish to +100 bullish)." col="tech_score" sortBy={sortBy} onSort={handleSort} />
                    <TipHeader label="Signal" tip="BloomLite deterministic research bias." col="conviction" sortBy={sortBy} onSort={handleSort} />
                    <th className="px-2.5 py-2.5 text-left font-medium text-[#929ba9] hidden lg:table-cell">Why It Stands Out</th>
                  </>
                )}

                {tab === "technical" && (
                  <>
                    <TipHeader label="RSI 14" tip="<30 oversold, >70 overbought." col="rsi_14" sortBy={sortBy} onSort={handleSort} />
                    <TipHeader label="ADX" tip=">25 indicates a strong directional trend." col="adx_14" sortBy={sortBy} onSort={handleSort} />
                    <TipHeader label="EMA Stack" tip="Alignment of 9/20/50/200 EMAs." col="ema_stack" sortBy={sortBy} onSort={handleSort} />
                    <TipHeader label="From 52H" tip="Distance below 52-week high." col="dist_52w_high_pct" sortBy={sortBy} onSort={handleSort} />
                    <TipHeader label="RS Rank" tip="Strength percentile vs NIFTY/SPY (0-99)." col="rs_rank" sortBy={sortBy} onSort={handleSort} />
                    <TipHeader label="Trend 0-8" tip="Minervini 8-rule uptrend template." col="minervini_score" sortBy={sortBy} onSort={handleSort} />
                    <TipHeader label="1M %" tip="Trailing 1-month return." col="perf_1m_pct" sortBy={sortBy} onSort={handleSort} />
                  </>
                )}

                {tab === "fundamental" && (
                  <>
                    <TipHeader label="Mkt Cap" tip="USD Billions (US) or INR Crores (India)." col="market_cap_display" sortBy={sortBy} onSort={handleSort} />
                    <TipHeader label="P/E" tip="Price to trailing earnings." col="pe_ttm" sortBy={sortBy} onSort={handleSort} />
                    <TipHeader label="ROE %" tip="Return on shareholder equity." col="roe_pct" sortBy={sortBy} onSort={handleSort} />
                    <TipHeader label="D/E" tip="Debt to equity ratio (<0.5 is safe)." col="debt_to_equity" sortBy={sortBy} onSort={handleSort} />
                    <TipHeader label="FCF %" tip="Free cash flow yield." col="fcf_yield_pct" sortBy={sortBy} onSort={handleSort} />
                    <TipHeader label="Div %" tip="Dividend yield." col="dividend_yield_pct" sortBy={sortBy} onSort={handleSort} />
                    <TipHeader label="Score 0-9" tip="Piotroski-style 9-point health score." col="piotroski_score" sortBy={sortBy} onSort={handleSort} />
                  </>
                )}

                {tab === "options" && (
                  <>
                    <TipHeader label="PCR" tip="Put/Call open interest ratio." col="pcr_oi" sortBy={sortBy} onSort={handleSort} />
                    <TipHeader label="IV Rank" tip="Option expensiveness (0=cheap, 100=rich)." col="iv_rank" sortBy={sortBy} onSort={handleSort} />
                    <TipHeader label="OI Buildup" tip="Price × OI 4-quadrant positioning." col="oi_buildup_quadrant" sortBy={sortBy} onSort={handleSort} />
                    <TipHeader label="Max Pain Δ" tip="Spot distance from Max Pain magnet." col="max_pain_dist_pct" sortBy={sortBy} onSort={handleSort} />
                    <TipHeader label="Flip Δ" tip="Spot distance from Gamma Flip." col="gamma_flip_dist_pct" sortBy={sortBy} onSort={handleSort} />
                    <TipHeader label="Basis %" tip="Futures premium/discount over spot." col="futures_basis_pct" sortBy={sortBy} onSort={handleSort} />
                  </>
                )}

                {tab === "world" && (
                  <>
                    <TipHeader label="Oil β" tip="Crude surge sensitivity (+ wins, - hurt)." col="oil_beta" sortBy={sortBy} onSort={handleSort} />
                    <TipHeader label="Rate β" tip="Rate-hike sensitivity." col="rate_beta" sortBy={sortBy} onSort={handleSort} />
                    <TipHeader label="Geo Risk" tip="Geopolitical sensitivity (0-1)." col="geopolitical_sensitivity" sortBy={sortBy} onSort={handleSort} />
                    <TipHeader label="Event Impact" tip="Avg projected p50 impact %." col="event_impact_p50_pct" sortBy={sortBy} onSort={handleSort} />
                    <TipHeader label="Stop" tip="Signal invalidation price." col="invalidation_price" sortBy={sortBy} onSort={handleSort} />
                    <TipHeader label="Trust" tip="Underlying feed status." col="data_status" sortBy={sortBy} onSort={handleSort} />
                  </>
                )}
              </tr>
            </thead>

            <tbody className="divide-y divide-[#1a1e25]">
              {rows.map((r) => {
                const pos = r.perf_1d_pct >= 0;
                const checked = compareIds.includes(r.symbol);
                return (
                  <tr
                    key={r.symbol}
                    onClick={() => setSelected(r)}
                    className="hover:bg-[#171a20] transition-colors cursor-pointer"
                  >
                    <td className="px-3 py-2.5 whitespace-nowrap">
                      <div className="flex items-center gap-1.5">
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={() => {}}
                          onClick={(e) => toggleCompare(r, e)}
                          aria-label={`Compare ${r.symbol}`}
                          className="accent-[#eceef1] cursor-pointer"
                        />
                        <button
                          onClick={(e) => toggleWatch(r, e)}
                          aria-label={`Star ${r.symbol}`}
                          className="cursor-pointer"
                        >
                          <Star
                            className={`h-3.5 w-3.5 ${r.in_watchlist ? "fill-[#eab308] text-[#eab308]" : "text-[#404856] hover:text-[#9aa1ac]"}`}
                          />
                        </button>
                      </div>
                    </td>
                    <td className="px-2.5 py-2.5 whitespace-nowrap">
                      <div className="flex items-center gap-1.5">
                        <span className="font-mono font-medium text-[#eceef1]">{r.symbol}</span>
                        <span className="text-[9.5px] font-mono text-[#929ba9]">{r.market}</span>
                        {r.has_active_shock && (
                          <span className="rounded bg-[#eab308]/15 text-[#fde047] px-1 text-[9px] font-mono">SHOCK</span>
                        )}
                      </div>
                      <div className="text-[10.5px] text-[#929ba9] truncate max-w-[160px]">{r.name}</div>
                    <div className="text-[10px] font-mono text-[#9aa1ac]">{r.freshness_label} · {r.data_status}</div>
                    </td>
                    <td className="px-2.5 py-2.5 text-right font-mono text-[#eceef1]">{r.price.toLocaleString()}</td>
                    <td className={`px-2.5 py-2.5 text-right font-mono font-medium ${pos ? "text-[#10b981]" : "text-[#f87171]"}`}>
                      {fmtSigned(r.perf_1d_pct)}
                    </td>
                    <td className="px-2.5 py-2.5 hidden md:table-cell">
                      <div className="flex justify-center">
                        <Sparkline points={r.sparkline_20d} positive={pos} />
                      </div>
                    </td>

                    {tab === "simple" && (
                      <>
                        <td className={`px-2.5 py-2.5 text-right font-mono ${r.rvol >= 1.5 ? "text-[#fde047]" : "text-[#9aa1ac]"}`}>
                          {r.rvol.toFixed(1)}x
                        </td>
                        <td className="px-2.5 py-2.5 text-right font-mono text-[#eceef1]">{r.quality_score}/100</td>
                        <td className={`px-2.5 py-2.5 text-right font-mono ${r.tech_score >= 15 ? "text-[#10b981]" : r.tech_score <= -15 ? "text-[#f87171]" : "text-[#9aa1ac]"}`}>
                          {r.technical_rating.replace("_", " ")}
                        </td>
                        <td className="px-2.5 py-2.5 text-right">
                          <SignalPill signal={{ action: r.signal_action, conviction: r.conviction }} />
                        </td>
                        <td className="px-2.5 py-2.5 text-[11px] text-[#9aa1ac] hidden lg:table-cell max-w-[220px] truncate">
                          {(r.matched_reasons || [])[0]}
                        </td>
                      </>
                    )}

                    {tab === "technical" && (
                      <>
                        <td className={`px-2.5 py-2.5 text-right font-mono ${r.rsi_14 <= 30 ? "text-[#10b981]" : r.rsi_14 >= 70 ? "text-[#f87171]" : "text-[#eceef1]"}`}>
                          {r.rsi_14.toFixed(1)}
                        </td>
                        <td className="px-2.5 py-2.5 text-right font-mono text-[#9aa1ac]">{r.adx_14.toFixed(1)}</td>
                        <td className={`px-2.5 py-2.5 text-right font-mono text-[10.5px] ${r.ema_stack.startsWith("BULL") ? "text-[#10b981]" : r.ema_stack.startsWith("BEAR") ? "text-[#f87171]" : "text-[#9aa1ac]"}`}>
                          {r.ema_stack.replace("_", " ")}
                        </td>
                        <td className="px-2.5 py-2.5 text-right font-mono text-[#9aa1ac]">{fmtSigned(r.dist_52w_high_pct, "%", 1)}</td>
                        <td className="px-2.5 py-2.5 text-right font-mono text-[#eceef1]">{r.rs_rank}</td>
                        <td className={`px-2.5 py-2.5 text-right font-mono ${r.minervini_score >= 6 ? "text-[#10b981]" : "text-[#9aa1ac]"}`}>
                          {r.minervini_score}/8
                        </td>
                        <td className={`px-2.5 py-2.5 text-right font-mono ${(r.perf_1m_pct ?? 0) >= 0 ? "text-[#10b981]" : "text-[#f87171]"}`}>
                          {fmtSigned(r.perf_1m_pct, "%", 1)}
                        </td>
                      </>
                    )}

                    {tab === "fundamental" && (
                      <>
                        <td className="px-2.5 py-2.5 text-right font-mono text-[#eceef1]">
                          {r.market_cap_display != null ? `${r.market_cap_display.toLocaleString()}${r.market_cap_unit}` : "—"}
                        </td>
                        <td className="px-2.5 py-2.5 text-right font-mono text-[#eceef1]">{fmtNum(r.pe_ttm, "x")}</td>
                        <td className={`px-2.5 py-2.5 text-right font-mono ${(r.roe_pct ?? 0) >= 15 ? "text-[#10b981]" : "text-[#9aa1ac]"}`}>
                          {fmtNum(r.roe_pct, "%")}
                        </td>
                        <td className={`px-2.5 py-2.5 text-right font-mono ${(r.debt_to_equity ?? 0) > 1.5 ? "text-[#f87171]" : "text-[#9aa1ac]"}`}>
                          {fmtNum(r.debt_to_equity, "x", 2)}
                        </td>
                        <td className="px-2.5 py-2.5 text-right font-mono text-[#9aa1ac]">{fmtNum(r.fcf_yield_pct, "%")}</td>
                        <td className="px-2.5 py-2.5 text-right font-mono text-[#9aa1ac]">{fmtNum(r.dividend_yield_pct, "%", 2)}</td>
                        <td className="px-2.5 py-2.5 text-right font-mono text-[#eceef1]">
                          {r.piotroski_score != null ? `${r.piotroski_score}/9` : "—"}
                        </td>
                      </>
                    )}

                    {tab === "options" && (
                      <>
                        <td className={`px-2.5 py-2.5 text-right font-mono ${r.pcr_oi >= 1.1 ? "text-[#10b981]" : r.pcr_oi <= 0.72 ? "text-[#f87171]" : "text-[#eceef1]"}`}>
                          {r.pcr_oi.toFixed(2)}
                        </td>
                        <td className="px-2.5 py-2.5 text-right font-mono text-[#eceef1]">{r.iv_rank.toFixed(0)}</td>
                        <td className="px-2.5 py-2.5 text-right font-mono text-[10.5px] text-[#9aa1ac]">
                          {r.oi_buildup_quadrant.replace(/_/g, " ")}
                        </td>
                        <td className="px-2.5 py-2.5 text-right font-mono text-[#9aa1ac]">{fmtSigned(r.max_pain_dist_pct, "%", 1)}</td>
                        <td className={`px-2.5 py-2.5 text-right font-mono ${r.dealer_regime === "NEGATIVE_GAMMA_AMPLIFYING" ? "text-[#eab308]" : "text-[#9aa1ac]"}`}>
                          {fmtSigned(r.gamma_flip_dist_pct, "%", 1)}
                        </td>
                        <td className="px-2.5 py-2.5 text-right font-mono text-[#9aa1ac]">{fmtSigned(r.futures_basis_pct, "%", 2)}</td>
                      </>
                    )}

                    {tab === "world" && (
                      <>
                        <td className={`px-2.5 py-2.5 text-right font-mono ${r.oil_beta >= 0.3 ? "text-[#10b981]" : r.oil_beta <= -0.3 ? "text-[#f87171]" : "text-[#9aa1ac]"}`}>
                          {fmtSigned(r.oil_beta, "", 2)}
                        </td>
                        <td className="px-2.5 py-2.5 text-right font-mono text-[#9aa1ac]">{fmtSigned(r.rate_beta, "", 2)}</td>
                        <td className="px-2.5 py-2.5 text-right font-mono text-[#eceef1]">{r.geopolitical_sensitivity.toFixed(2)}</td>
                        <td className={`px-2.5 py-2.5 text-right font-mono ${r.event_impact_p50_pct > 0 ? "text-[#10b981]" : r.event_impact_p50_pct < 0 ? "text-[#f87171]" : "text-[#929ba9]"}`}>
                          {fmtSigned(r.event_impact_p50_pct, "%", 1)}
                        </td>
                        <td className="px-2.5 py-2.5 text-right font-mono text-[#f87171]">
                          {r.invalidation_price ? r.invalidation_price.toLocaleString() : "—"}
                        </td>
                        <td className="px-2.5 py-2.5 text-right font-mono text-[10px] text-[#929ba9]">{r.data_status}</td>
                      </>
                    )}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      {/* Floating Bottom Comparison Dock */}
      {compareIds.length > 0 && (
        <div className="fixed bottom-4 w-max max-w-[95vw] flex-wrap left-1/2 -translate-x-1/2 z-40 rounded-md border border-[#323844] bg-[#171a20] px-4 py-2 shadow-2xl flex items-center gap-3 text-xs">
          <span className="font-mono text-[#eceef1]">Compare ({compareIds.length}/4):</span>
          <span className="text-[#9aa1ac] font-mono">{compareIds.join(", ")}</span>
          <button
            disabled={compareRows.length < 2}
            onClick={() => setShowCompare(true)}
            className="rounded bg-[#eceef1] text-[#0a0b0d] px-3 py-1 font-semibold cursor-pointer disabled:opacity-40"
          >
            Compare Side-by-Side
          </button>
          <button onClick={() => setCompareRows([])} className="text-[#929ba9] hover:text-white cursor-pointer" aria-label="Clear compare">
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      )}

      {/* Side-by-Side Compare Modal */}
      {showCompare && compareRows.length >= 2 && (
        <div className="fixed inset-0 z-50 bg-black/70 flex items-center justify-center p-4" onClick={() => setShowCompare(false)}>
          <div className="terminal-panel max-w-4xl w-full p-5 space-y-4 max-h-[85vh] overflow-auto" onClick={(e) => e.stopPropagation()}>
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-semibold text-[#eceef1]">Side-by-Side Stock Comparison</h2>
              <button onClick={() => setShowCompare(false)} className="text-[#929ba9] hover:text-white cursor-pointer" aria-label="Close comparison">
                <X className="h-4 w-4" />
              </button>
            </div>
            <table className="w-full text-xs tabular-nums">
              <thead className="border-b border-[#23272f] text-[#9aa1ac]">
                <tr>
                  <th className="py-2 text-left">Metric</th>
                  {compareRows.map((c) => (
                    <th key={c.symbol} className="py-2 text-right font-mono text-[#eceef1]">{c.symbol}</th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y divide-[#1a1e25]">
                {[
                  ["Data", (c: ScreenerRow) => `${c.freshness_label} · ${c.data_status}`],
                  ["Price", (c: ScreenerRow) => `${c.price.toLocaleString()} ${c.currency}`],
                  ["1D / 1M %", (c: ScreenerRow) => `${fmtSigned(c.perf_1d_pct, "%", 1)} / ${fmtSigned(c.perf_1m_pct, "%", 1)}`],
                  ["Signal", (c: ScreenerRow) => `${c.signal_action.replace(/_/g, " ")} (${c.conviction}%)`],
                  ["Quality Score", (c: ScreenerRow) => `${c.quality_score}/100`],
                  ["P/E / ROE", (c: ScreenerRow) => `${fmtNum(c.pe_ttm, "x")} / ${fmtNum(c.roe_pct, "%")}`],
                  ["Debt/Equity", (c: ScreenerRow) => fmtNum(c.debt_to_equity, "x", 2)],
                  ["RSI / ADX / RS", (c: ScreenerRow) => `${c.rsi_14} / ${c.adx_14} / ${c.rs_rank}`],
                  ["Minervini Trend", (c: ScreenerRow) => `${c.minervini_score}/8`],
                  ["Modeled PCR / IV Rank", (c: ScreenerRow) => `${c.pcr_oi.toFixed(2)} / ${c.iv_rank.toFixed(0)}`],
                  ["OI Quadrant", (c: ScreenerRow) => c.oi_buildup_quadrant.replace(/_/g, " ")],
                  ["Oil Beta", (c: ScreenerRow) => fmtSigned(c.oil_beta, "", 2)],
                  ["Invalidation Stop", (c: ScreenerRow) => (c.invalidation_price ? c.invalidation_price.toLocaleString() : "—")],
                ].map(([label, fn]) => (
                  <tr key={label as string}>
                    <td className="py-2 text-[#9aa1ac]">{label as string}</td>
                    {compareRows.map((c) => (
                      <td key={c.symbol} className="py-2 text-right font-mono text-[#eceef1]">
                        {(fn as (x: ScreenerRow) => string)(c)}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Slide-Over "Why This Matched" Explanation Drawer */}
      {selected && (
        <div className="fixed inset-0 z-50 bg-black/60 flex justify-end" onClick={() => setSelected(null)}>
          <div
            className="w-full max-w-md bg-[#0f1115] border-l border-[#23272f] h-full overflow-y-auto p-5 space-y-5"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-start justify-between gap-2 pb-3 border-b border-[#1c2027]">
              <div>
                <div className="flex items-center gap-2">
                  <h2 className="text-lg font-mono font-semibold text-[#eceef1]">{selected.symbol}</h2>
                  <span className="text-[10.5px] font-mono text-[#929ba9]">{selected.market} · {selected.freshness_label} · {selected.data_status}</span>
                </div>
                <p className="text-xs text-[#9aa1ac]">{selected.name} · {selected.sector_name}</p>
              </div>
              <button onClick={() => setSelected(null)} className="text-[#929ba9] hover:text-white cursor-pointer" aria-label="Close drawer">
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="flex items-center justify-between">
              <div className="tabular-nums">
                <div className="text-2xl font-mono font-semibold text-[#eceef1]">
                  {selected.price.toLocaleString()} <span className="text-xs text-[#929ba9]">{selected.currency}</span>
                </div>
                <div className={`text-xs font-mono ${selected.perf_1d_pct >= 0 ? "text-[#10b981]" : "text-[#f87171]"}`}>
                  {fmtSigned(selected.perf_1d_pct)} today · RVOL {selected.rvol.toFixed(1)}x
                </div>
              </div>
              <SignalPill signal={{ action: selected.signal_action, conviction: selected.conviction }} />
            </div>

            {/* Matched rules */}
            <div className="terminal-panel p-3.5 space-y-1.5">
              <div className="text-[10.5px] font-mono uppercase text-[#929ba9]">Why this matched</div>
              {res?.effective_query && <p className="text-xs text-[#9aa1ac]">{res.plain_english_summary}</p>}
              {(selected.matched_reasons || []).map((reason, i) => (
                <div key={i} className="text-xs text-[#eceef1]">• {reason}</div>
              ))}
            </div>

            {/* 5-Axis Snowflake Radar */}
            <div className="terminal-panel p-3.5">
              <div className="flex items-center justify-between text-[10.5px] font-mono uppercase text-[#929ba9] mb-1">
                <span>5-Axis Quality Radar</span>
                <span className="text-[#eceef1]">{selected.quality_score}/100</span>
              </div>
              <SnowflakeRadar snowflake={selected.snowflake} />
            </div>

            {/* Traffic-light checklist */}
            <div className="space-y-1.5">
              <div className="text-[10.5px] font-mono uppercase text-[#929ba9]">Quick Health Checks</div>
              {selected.checks.map((c) => {
                const Icon = c.status === "PASS" ? CheckCircle2 : c.status === "FLAG" ? ShieldAlert : AlertTriangle;
                const col =
                  c.status === "PASS" ? "text-[#10b981]" : c.status === "FLAG" ? "text-[#f87171]" : "text-[#eab308]";
                return (
                  <div key={c.label} className="flex items-center justify-between rounded border border-[#1d2129] bg-[#111317] px-3 py-2 text-xs">
                    <span className="inline-flex items-center gap-2 text-[#eceef1]">
                      <Icon className={`h-3.5 w-3.5 ${col}`} /> {c.label}
                    </span>
                    <span className="font-mono text-[#9aa1ac]">{c.detail}</span>
                  </div>
                );
              })}
            </div>

            {/* Plain-English Pros / Cons */}
            {(selected.pros.length > 0 || selected.cons.length > 0) && (
              <div className="grid grid-cols-1 gap-2.5 text-xs">
                {selected.pros.length > 0 && (
                  <div className="rounded border border-[#10b981]/25 bg-[#10b981]/[0.05] p-3 space-y-1">
                    <div className="font-mono text-[10px] uppercase text-[#10b981]">Pros</div>
                    {selected.pros.map((p, i) => <div key={i} className="text-[#d1fae5]">+ {p}</div>)}
                  </div>
                )}
                {selected.cons.length > 0 && (
                  <div className="rounded border border-[#e5484d]/25 bg-[#e5484d]/[0.05] p-3 space-y-1">
                    <div className="font-mono text-[10px] uppercase text-[#f87171]">Watch Out</div>
                    {selected.cons.map((p, i) => <div key={i} className="text-[#fecaca]">− {p}</div>)}
                  </div>
                )}
              </div>
            )}

            {/* Options & Playbook */}
            <div className="terminal-panel p-3.5 space-y-1.5 text-xs">
              <div className="text-[10.5px] font-mono uppercase text-[#929ba9]">Options &amp; Risk Playbook</div>
              <p className="text-[#9aa1ac] leading-relaxed">{selected.options_eli10}</p>
              {selected.invalidation_price && (
                <div className="font-mono text-[11px] text-[#f87171]">
                  Stop / Invalidation: {selected.invalidation_price.toLocaleString()} {selected.currency}
                </div>
              )}
              {selected.causal_path.length > 0 && (
                <div className="text-[11px] text-[#9aa1ac] pt-1">
                  World path: <span className="text-[#eceef1]">{selected.causal_path.join(" → ")}</span>
                </div>
              )}
            </div>

            <div className="flex gap-2">
              <Link
                href={`/stock/${encodeURIComponent(selected.symbol)}`}
                className="flex-1 text-center rounded-md bg-[#eceef1] hover:bg-white text-[#0a0b0d] py-2 text-xs font-semibold"
              >
                Full Stock View
              </Link>
              <Link
                href={`/derivatives?symbol=${encodeURIComponent(selected.symbol)}`}
                className="flex-1 text-center rounded-md border border-[#2a2f3a] bg-[#171a20] hover:border-[#404856] text-[#eceef1] py-2 text-xs font-medium"
              >
                Options Chain
              </Link>
            </div>
            <div className="text-[10px] text-[#929ba9] text-center">
              Personal Research Signal — Not SEBI/SEC Registered Advice
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
