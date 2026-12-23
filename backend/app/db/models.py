"""SQLAlchemy 2.0 DB layer with WAL mode + immutable append-only triggers for ledger & raw artifacts."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    Integer,
    String,
    Text,
    UniqueConstraint,
    create_engine,
    event,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import get_settings
from app.core.security import sha256_hex


class Base(DeclarativeBase):
    pass


class RawArtifact(Base):
    """Immutable raw source document vault (UPDATE/DELETE blocked by DB triggers)."""

    __tablename__ = "raw_artifacts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    raw_sha256: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    source_id: Mapped[str] = mapped_column(String(100), index=True, nullable=False)
    source_tier: Mapped[str] = mapped_column(String(32), nullable=False)
    source_url: Mapped[str] = mapped_column(Text, nullable=False)
    published_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    fetched_at_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), nullable=False
    )
    raw_text: Mapped[str] = mapped_column(Text, nullable=False)


class PredictionLedgerRow(Base):
    """Hash-chained append-only point-in-time ledger for impacts & recommendations."""

    __tablename__ = "prediction_ledger"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    prediction_id: Mapped[str] = mapped_column(String(80), unique=True, index=True, nullable=False)
    kind: Mapped[str] = mapped_column(String(24), index=True, nullable=False)  # IMPACT | SIGNAL
    symbol: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    market: Mapped[str] = mapped_column(String(12), nullable=False)
    horizon: Mapped[str] = mapped_column(String(12), nullable=False)
    model_version: Mapped[str] = mapped_column(String(40), nullable=False)
    as_of_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True, nullable=False)
    reference_price: Mapped[float] = mapped_column(Float, nullable=False)
    p10_pct: Mapped[float] = mapped_column(Float, nullable=False)
    p50_pct: Mapped[float] = mapped_column(Float, nullable=False)
    p90_pct: Mapped[float] = mapped_column(Float, nullable=False)
    prob_up: Mapped[float] = mapped_column(Float, nullable=False)
    signal_action: Mapped[str] = mapped_column(String(32), default="NEUTRAL_WATCH")
    conviction: Mapped[int] = mapped_column(Integer, default=50)
    feature_snapshot_json: Mapped[str] = mapped_column(Text, nullable=False)
    prev_row_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    row_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)


class PredictionOutcomeRow(Base):
    """Realized abnormal return & signal PnL joined strictly AFTER horizon closes."""

    __tablename__ = "prediction_outcomes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    prediction_id: Mapped[str] = mapped_column(String(80), unique=True, index=True, nullable=False)
    evaluated_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    realized_price: Mapped[float] = mapped_column(Float, nullable=False)
    realized_return_pct: Mapped[float] = mapped_column(Float, nullable=False)
    abnormal_return_pct: Mapped[float] = mapped_column(Float, nullable=False)
    inside_80_band: Mapped[bool] = mapped_column(Boolean, nullable=False)
    direction_correct: Mapped[bool] = mapped_column(Boolean, nullable=False)
    brier_error: Mapped[float] = mapped_column(Float, nullable=False)
    pinball_loss: Mapped[float] = mapped_column(Float, nullable=False)
    signal_pnl_pct: Mapped[float] = mapped_column(Float, default=0.0)


class SourceObservation(Base):
    """One observation per artifact, source and verdict, even after restart."""

    __tablename__ = "source_observations"
    source_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    raw_sha256: Mapped[str] = mapped_column(String(64), primary_key=True)
    confirmed: Mapped[bool] = mapped_column(Boolean, primary_key=True)


class SourceTrustRecord(Base):
    """Bayesian Beta-Binomial reliability priors per news/data source."""

    __tablename__ = "source_trust"

    source_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    source_tier: Mapped[str] = mapped_column(String(32), nullable=False)
    alpha: Mapped[float] = mapped_column(Float, nullable=False, default=5.0)
    beta: Mapped[float] = mapped_column(Float, nullable=False, default=2.0)
    total_events: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    confirmed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    retracted: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    updated_at_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), nullable=False
    )


class AlertLogRow(Base):
    """Deduplicated alert dispatch history for Discord / Email cooldown tracking."""

    __tablename__ = "alert_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    dedupe_key: Mapped[str] = mapped_column(String(160), index=True, nullable=False)
    channel: Mapped[str] = mapped_column(String(32), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)  # SENT | DRY_RUN | COOLDOWN | FAILED
    sent_at_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), nullable=False
    )


class SavedScreenRow(Base):
    """User-saved custom screener queries & filter presets."""

    __tablename__ = "saved_screens"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    screen_id: Mapped[str] = mapped_column(String(80), unique=True, index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    query: Mapped[str] = mapped_column(Text, default="", nullable=False)
    filters_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    market: Mapped[str] = mapped_column(String(16), default="ALL", nullable=False)
    created_at_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), nullable=False
    )


class WatchlistRow(Base):
    """Personal pinned stock watchlist with optional note."""

    __tablename__ = "watchlist_items"

    symbol: Mapped[str] = mapped_column(String(32), primary_key=True)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    added_at_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), nullable=False
    )


class ProviderCacheRow(Base):
    """Persistent L2 disk cache for free API payloads (prevents re-hammering on restart)."""

    __tablename__ = "provider_cache"
    __table_args__ = (UniqueConstraint("provider", "symbol", "data_type", name="uq_provider_symbol_type"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    provider: Mapped[str] = mapped_column(String(40), index=True, nullable=False)
    symbol: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    data_type: Mapped[str] = mapped_column(String(40), index=True, nullable=False)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="OK", nullable=False)
    fetched_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True, nullable=False)


class UniverseSymbolRow(Base):
    """Managed equity scanner universe (Core 49 + NIFTY 50/500 + S&P 100/500)."""

    __tablename__ = "universe_symbols"

    symbol: Mapped[str] = mapped_column(String(32), primary_key=True)
    company_name: Mapped[str] = mapped_column(String(140), nullable=False)
    market: Mapped[str] = mapped_column(String(8), index=True, nullable=False)
    sector: Mapped[str] = mapped_column(String(64), default="OTHER", nullable=False)
    index_tag: Mapped[str] = mapped_column(String(32), default="CORE", nullable=False)
    adv_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    updated_at_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), nullable=False
    )


class ScanSnapshotRow(Base):
    """Latest precomputed 3-stage screener snapshot per (as_of_date, symbol)."""

    __tablename__ = "scan_snapshots"
    __table_args__ = (UniqueConstraint("as_of_date", "symbol", name="uq_scan_date_symbol"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    as_of_date: Mapped[str] = mapped_column(String(16), index=True, nullable=False)
    symbol: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    market: Mapped[str] = mapped_column(String(8), index=True, nullable=False)
    stage: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    rank_score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    pass_reason: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    metrics_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)


class PortfolioSettingsRow(Base):
    """Single-row personal paper-portfolio capital & risk guardrail settings."""

    __tablename__ = "portfolio_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    base_currency: Mapped[str] = mapped_column(String(8), default="INR", nullable=False)
    starting_capital_inr: Mapped[float] = mapped_column(Float, default=500000.0, nullable=False)
    starting_capital_usd: Mapped[float] = mapped_column(Float, default=10000.0, nullable=False)
    max_risk_per_trade_pct: Mapped[float] = mapped_column(Float, default=1.0, nullable=False)
    max_portfolio_heat_pct: Mapped[float] = mapped_column(Float, default=6.0, nullable=False)
    max_sector_weight_pct: Mapped[float] = mapped_column(Float, default=30.0, nullable=False)
    max_single_position_pct: Mapped[float] = mapped_column(Float, default=15.0, nullable=False)
    updated_at_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), nullable=False
    )


class PaperPositionRow(Base):
    """Open & closed paper trades with immutable entry reference, stop/target & estimated fees."""

    __tablename__ = "paper_positions"

    position_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    symbol: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    company_name: Mapped[str] = mapped_column(String(140), default="", nullable=False)
    sector: Mapped[str] = mapped_column(String(64), default="OTHER", nullable=False)
    market: Mapped[str] = mapped_column(String(8), index=True, nullable=False)
    side: Mapped[str] = mapped_column(String(8), default="LONG", nullable=False)
    qty: Mapped[float] = mapped_column(Float, nullable=False)
    avg_entry: Mapped[float] = mapped_column(Float, nullable=False)
    stop_price: Mapped[float] = mapped_column(Float, nullable=False)
    target_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    status: Mapped[str] = mapped_column(String(16), index=True, default="OPEN", nullable=False)
    opened_at_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), nullable=False
    )
    exit_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    closed_at_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    est_fees_paid: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    realized_pnl: Mapped[float | None] = mapped_column(Float, nullable=True)
    signal_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)


class PaperThesisRow(Base):
    """Optional entry review, retained separately from editable paper positions."""

    __tablename__ = "paper_theses"
    position_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    premise: Mapped[str] = mapped_column(Text)
    failure_case: Mapped[str] = mapped_column(Text)
    risk_checked: Mapped[bool] = mapped_column(Boolean)
    catalysts_checked: Mapped[bool] = mapped_column(Boolean)


class DailySkewRow(Base):
    __tablename__ = "daily_option_skew"
    symbol: Mapped[str] = mapped_column(String(32), primary_key=True)
    session_date: Mapped[str] = mapped_column(String(10), primary_key=True)
    tenor: Mapped[int] = mapped_column(Integer, primary_key=True)
    expiry: Mapped[str] = mapped_column(String(10))
    skew: Mapped[float] = mapped_column(Float)


class PortfolioEquityPointRow(Base):
    """Daily paper-equity snapshot per market for tracking vs NIFTY 50 / S&P 500."""

    __tablename__ = "portfolio_equity_points"
    __table_args__ = (UniqueConstraint("as_of_date", "market", name="uq_equity_date_market"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    as_of_date: Mapped[str] = mapped_column(String(16), index=True, nullable=False)
    market: Mapped[str] = mapped_column(String(8), index=True, nullable=False)
    equity_value: Mapped[float] = mapped_column(Float, nullable=False)
    cash_value: Mapped[float] = mapped_column(Float, nullable=False)
    benchmark_value: Mapped[float | None] = mapped_column(Float, nullable=True)


_engine = None
_SessionLocal = None


def compute_ledger_row_hash(prev_hash: str, payload: dict) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return sha256_hex(f"{prev_hash}|{canonical}")


def _install_immutability_triggers(engine) -> None:
    dialect = engine.dialect.name
    with engine.begin() as conn:
        if dialect == "sqlite":
            for table in ("raw_artifacts", "prediction_ledger"):
                conn.execute(
                    text(
                        f"""
                        CREATE TRIGGER IF NOT EXISTS prevent_update_{table}
                        BEFORE UPDATE ON {table}
                        BEGIN
                            SELECT RAISE(ABORT, 'Immutable table: UPDATE forbidden on {table}');
                        END;
                        """
                    )
                )
                conn.execute(
                    text(
                        f"""
                        CREATE TRIGGER IF NOT EXISTS prevent_delete_{table}
                        BEFORE DELETE ON {table}
                        BEGIN
                            SELECT RAISE(ABORT, 'Immutable table: DELETE forbidden on {table}');
                        END;
                        """
                    )
                )
        elif dialect == "postgresql":
            conn.execute(
                text(
                    """
                    CREATE OR REPLACE FUNCTION bloomlite_forbid_mutation()
                    RETURNS trigger AS $$
                    BEGIN
                        RAISE EXCEPTION 'Immutable table: % forbidden on %', TG_OP, TG_TABLE_NAME;
                    END;
                    $$ LANGUAGE plpgsql;
                    """
                )
            )
            for table in ("raw_artifacts", "prediction_ledger"):
                installed = conn.scalar(
                    text("SELECT 1 FROM pg_trigger WHERE tgrelid = to_regclass(:table) AND tgname = :name"),
                    {"table": table, "name": f"prevent_mutation_{table}"},
                )
                if installed:
                    continue
                conn.execute(
                    text(
                        f"""
                        CREATE TRIGGER prevent_mutation_{table}
                        BEFORE UPDATE OR DELETE ON {table}
                        FOR EACH ROW EXECUTE FUNCTION bloomlite_forbid_mutation();
                        """
                    )
                )


def init_db(database_url: str | None = None):
    global _engine, _SessionLocal
    url = database_url or get_settings().database_url
    connect_args = {}
    if url.startswith("sqlite"):
        db_path = url.replace("sqlite:///", "", 1)
        if db_path and db_path != ":memory:" and url != "sqlite://":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        connect_args = {"check_same_thread": False}
    options = {"poolclass": StaticPool} if url in ("sqlite://", "sqlite:///:memory:") else {}
    engine = create_engine(url, connect_args=connect_args, future=True, **options)

    if url.startswith("sqlite"):
        @event.listens_for(engine, "connect")
        def _set_sqlite_pragmas(dbapi_conn, _record):
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL;")
            cur.execute("PRAGMA foreign_keys=ON;")
            cur.execute("PRAGMA recursive_triggers=ON;")
            cur.execute("PRAGMA synchronous=NORMAL;")
            cur.close()

    Base.metadata.create_all(engine)
    _install_immutability_triggers(engine)
    _engine = engine
    _SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    return engine


def get_session() -> Session:
    if _SessionLocal is None:
        init_db()
    assert _SessionLocal is not None
    return _SessionLocal()


def serialize_writes(db: Session, table: type[Base]) -> None:
    """Acquire a transaction-scoped lock before reading state for a dependent write."""
    if db.get_bind().dialect.name == "sqlite":
        db.execute(text("BEGIN IMMEDIATE"))
    else:
        db.execute(text(f"LOCK TABLE {table.__tablename__} IN SHARE ROW EXCLUSIVE MODE"))


def reset_engine_for_tests(database_url: str):
    global _engine, _SessionLocal
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _SessionLocal = None
    return init_db(database_url)
