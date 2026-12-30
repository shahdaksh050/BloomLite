"""Cooldown-deduplicated Discord Webhook (with PNG chart upload!) & Email SMTP alert dispatcher."""

from __future__ import annotations

import asyncio
import json
import smtplib
import ssl
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from pathlib import Path
from urllib.parse import urlparse

import httpx
from sqlalchemy import and_, desc, or_, select

from app.core.config import get_settings
from app.core.security import validate_external_url
from app.db.models import AlertLogRow, get_session, serialize_writes


def _reserve_alert(dedupe_key: str, channel: str, severity: str, title: str) -> int | None:
    """Claim delivery atomically. An interrupted sender's claim expires after two minutes."""
    now = datetime.now(UTC)
    cutoff = now - timedelta(seconds=get_settings().alert_cooldown_seconds)
    with get_session() as db:
        serialize_writes(db, AlertLogRow)
        blocked = db.scalar(select(AlertLogRow.id).where(
            AlertLogRow.dedupe_key == dedupe_key,
            AlertLogRow.channel == channel,
            or_(
                and_(AlertLogRow.status == "SENT", AlertLogRow.sent_at_utc >= cutoff),
                and_(AlertLogRow.status == "SENDING", AlertLogRow.sent_at_utc >= now - timedelta(minutes=2)),
            ),
        ).limit(1))
        if blocked:
            return None
        row = AlertLogRow(dedupe_key=dedupe_key, channel=channel, severity=severity, title=title[:500], status="SENDING")
        db.add(row)
        db.commit()
        return row.id


def _finish_alert(reservation: int, status: str) -> None:
    with get_session() as db:
        row = db.get(AlertLogRow, reservation)
        row.sent_at_utc = datetime.now(UTC)
        row.status = status
        db.commit()


def _log_alert(dedupe_key: str, channel: str, severity: str, title: str, status: str) -> None:
    with get_session() as db:
        db.add(AlertLogRow(dedupe_key=dedupe_key, channel=channel, severity=severity, title=title[:500], status=status))
        db.commit()


_DISCORD_WEBHOOK_HOSTS = {"discord.com", "discordapp.com", "ptb.discord.com", "canary.discord.com"}


def _validate_discord_webhook(url: str) -> str:
    validated = validate_external_url(url)
    parsed = urlparse(validated)
    host = (parsed.hostname or "").lower()
    if parsed.scheme.lower() != "https" or host not in _DISCORD_WEBHOOK_HOSTS or not parsed.path.startswith("/api/webhooks/"):
        raise ValueError("Invalid Discord webhook URL")
    return validated


async def send_discord_alert(
    *,
    dedupe_key: str,
    title: str,
    description: str,
    severity: str = "HIGH",
    fields: list[dict] | None = None,
    chart_path: Path | None = None,
    is_shock: bool = False,
) -> dict:
    """Send a rich Discord embed (+ optional rendered PNG chart snapshot)."""
    cfg = get_settings()
    webhook = (cfg.discord_shock_webhook_url if is_shock and cfg.discord_shock_webhook_url else cfg.discord_webhook_url).strip()
    color = {"CRITICAL": 0xF43F5E, "HIGH": 0xF59E0B, "MEDIUM": 0x38BDF8, "LOW": 0x10B981}.get(severity, 0x38BDF8)
    embed: dict = {
        "title": title[:250],
        "description": description[:3800],
        "color": color,
        "fields": (fields or [])[:8],
        "footer": {"text": "Personal Research Signal — Not SEBI/SEC Registered Advice"},
        "timestamp": datetime.now(UTC).isoformat(),
    }
    if chart_path and chart_path.exists():
        embed["image"] = {"url": f"attachment://{chart_path.name}"}

    if not webhook:
        _log_alert(dedupe_key, "DISCORD", severity, title, "DRY_RUN")
        return {"channel": "DISCORD", "status": "DRY_RUN", "embed": embed}

    reservation = _reserve_alert(dedupe_key, "DISCORD", severity, title)
    if reservation is None:
        return {"channel": "DISCORD", "status": "COOLDOWN"}
    try:
        await asyncio.to_thread(_validate_discord_webhook, webhook)
        async with httpx.AsyncClient(timeout=12.0, follow_redirects=False, trust_env=False) as client:
            if chart_path and chart_path.exists():
                files = {"files[0]": (chart_path.name, chart_path.read_bytes(), "image/png")}
                data = {"payload_json": json.dumps({"embeds": [embed]})}
                resp = await client.post(webhook, data=data, files=files)
            else:
                resp = await client.post(webhook, json={"embeds": [embed]})
            resp.raise_for_status()
        _finish_alert(reservation, "SENT")
        return {"channel": "DISCORD", "status": "SENT"}
    except (httpx.HTTPError, ValueError, OSError) as exc:
        _finish_alert(reservation, "FAILED")
        return {"channel": "DISCORD", "status": "FAILED", "error": type(exc).__name__}


def send_email_alert(
    *,
    dedupe_key: str,
    subject: str,
    body_text: str,
    severity: str = "CRITICAL",
    chart_path: Path | None = None,
) -> dict:
    """Send an SMTP Email alert (+ optional PNG chart attachment)."""
    cfg = get_settings()
    if not cfg.has_smtp:
        _log_alert(dedupe_key, "EMAIL", severity, subject, "DRY_RUN")
        return {"channel": "EMAIL", "status": "DRY_RUN", "subject": subject}

    reservation = _reserve_alert(dedupe_key, "EMAIL", severity, subject)
    if reservation is None:
        return {"channel": "EMAIL", "status": "COOLDOWN"}
    try:
        safe_subject = subject.replace("\r", " ").replace("\n", " ").strip()[:240]
        msg = EmailMessage()
        msg["Subject"] = f"[BloomLite {severity}] {safe_subject}"
        msg["From"] = cfg.smtp_from or cfg.smtp_user
        msg["To"] = cfg.smtp_to
        msg.set_content(f"{body_text}\n\n---\nPersonal Research Signal — Not SEBI/SEC Registered Advice")
        if chart_path and chart_path.exists():
            msg.add_attachment(chart_path.read_bytes(), maintype="image", subtype="png", filename=chart_path.name)
        with smtplib.SMTP(cfg.smtp_host, cfg.smtp_port, timeout=15) as server:
            if cfg.smtp_use_tls:
                server.starttls(context=ssl.create_default_context())
            if cfg.smtp_user and cfg.smtp_pass:
                server.login(cfg.smtp_user, cfg.smtp_pass)
            server.send_message(msg)
        _finish_alert(reservation, "SENT")
        return {"channel": "EMAIL", "status": "SENT"}
    except (ValueError, OSError, smtplib.SMTPException) as exc:
        _finish_alert(reservation, "FAILED")
        return {"channel": "EMAIL", "status": "FAILED", "error": type(exc).__name__}


def get_recent_alert_logs(limit: int = 30) -> list[dict]:
    with get_session() as db:
        rows = list(db.scalars(select(AlertLogRow).order_by(desc(AlertLogRow.id)).limit(limit)))
    return [
        {
            "dedupe_key": r.dedupe_key,
            "channel": r.channel,
            "severity": r.severity,
            "title": r.title,
            "status": r.status,
            "sent_at_utc": r.sent_at_utc.isoformat(),
        }
        for r in rows
    ]
