"""Ultra-fast dark-mode PNG chart snapshot renderer for Bellwether Shock & Discord/Email alerts."""

from __future__ import annotations

import logging
import re
from pathlib import Path
from threading import Lock

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from app.core.config import get_settings

_PLOT_LOCK = Lock()


def render_shock_chart(
    *,
    shock_id: str,
    symbol: str,
    name: str,
    currency: str,
    prev_close: float,
    current_price: float,
    change_pct: float,
    rvol: float,
    vwap: float | None = None,
    direction: str = "SURGE",
    prices: list[float] | None = None,
) -> Path | None:
    """Chart observed daily prices, falling back to the two known prices."""
    if not re.fullmatch(r"[A-Za-z0-9_&-]+", shock_id):
        raise ValueError("Invalid chart identifier")
    fig = None
    _PLOT_LOCK.acquire()
    try:
        out_dir = Path(get_settings().charts_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / f"{shock_id}.png"

        if out_path.is_file() and out_path.stat().st_size > 0:
            return out_path
        series = prices if prices and len(prices) >= 2 else [prev_close, current_price]
        x = np.arange(len(series))
        y = np.array(series, dtype=float)

        accent = "#10b981" if direction == "SURGE" else "#e5484d"
        fill_color = "#10b98128" if direction == "SURGE" else "#e5484d28"
        bg = "#0a0b0d"
        panel = "#111317"
        grid_c = "#23272f"

        fig, ax = plt.subplots(figsize=(8, 4.2), dpi=130)
        fig.patch.set_facecolor(bg)
        ax.set_facecolor(panel)
        ax.grid(True, color=grid_c, linewidth=0.6, alpha=0.8)
        ax.tick_params(colors="#9aa1ac", labelsize=8)
        for spine in ax.spines.values():
            spine.set_color(grid_c)

        ax.plot(x, y, color=accent, linewidth=2.2, label=f"{symbol} Price")
        ax.fill_between(x, y, y.min(), color=fill_color)
        ax.axhline(prev_close, color="#64748b", linestyle="--", linewidth=1.0, label=f"Prev Close {prev_close:,.2f}")
        if vwap and vwap > 0:
            ax.axhline(vwap, color="#38bdf8", linestyle=":", linewidth=1.2, label=f"VWAP {vwap:,.2f}")

        # Highlight shock point
        ax.scatter([x[-1]], [y[-1]], color=accent, s=55, zorder=5, edgecolors="white", linewidths=0.8)
        ax.annotate(
            f"{current_price:,.2f} ({change_pct:+.2f}%)",
            xy=(x[-1], y[-1]),
            xytext=(-10, 12 if direction == "SURGE" else -18),
            textcoords="offset points",
            color="white",
            fontsize=8.5,
            fontweight="bold",
            ha="right",
            bbox={"boxstyle": "round,pad=0.3", "fc": accent, "ec": "none", "alpha": 0.92},
        )

        ax.set_title(
            f"BLOOMLITE SHOCK ALERT  •  {symbol} ({name})   |   {direction} {change_pct:+.2f}%   |   RVOL {rvol:.1f}x",
            color="#f8fafc",
            fontsize=9.5,
            fontweight="bold",
            pad=10,
            loc="left",
        )
        ax.set_ylabel(currency, color="#94a3b8", fontsize=8)
        ax.legend(loc="upper left", frameon=False, fontsize=7.5, labelcolor="#cbd5e1")

        if len(series) == 2:
            ax.set_xticks([0, 1], ["Previous close", "Latest"])
        else:
            ax.set_xlabel("Daily prices (oldest → latest)", color="#9aa1ac", fontsize=8)

        fig.tight_layout(pad=1.0)
        from tempfile import NamedTemporaryFile
        with NamedTemporaryFile(dir=out_dir, suffix=".png", delete=False) as tmp:
            temp_path = Path(tmp.name)
        try:
            fig.savefig(temp_path, facecolor=bg, edgecolor="none")
            temp_path.replace(out_path)
        finally:
            temp_path.unlink(missing_ok=True)
        return out_path
    except (OSError, ValueError, RuntimeError):
        logging.getLogger(__name__).exception("Chart generation failed")
        return None
    finally:
        if fig is not None:
            plt.close(fig)
        _PLOT_LOCK.release()
