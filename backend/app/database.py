"""
database.py – SQLite initialization and connection management for SYSTEMOS.
All tables are created here on first run.
"""

import sqlite3
import threading
from pathlib import Path

DB_PATH = Path(__file__).parent.parent / "systemos.db"

# Thread-local storage for connections
_local = threading.local()


def get_connection() -> sqlite3.Connection:
    """Return a thread-local SQLite connection."""
    if not hasattr(_local, "conn") or _local.conn is None:
        _local.conn = sqlite3.connect(str(DB_PATH), check_same_thread=False, timeout=30.0)
        _local.conn.row_factory = sqlite3.Row
        _local.conn.execute("PRAGMA journal_mode=WAL")
        _local.conn.execute("PRAGMA busy_timeout=30000")
        _local.conn.execute("PRAGMA foreign_keys=ON")
    return _local.conn


def close_connection():
    """Close the thread-local connection if open."""
    if hasattr(_local, "conn") and _local.conn:
        _local.conn.close()
        _local.conn = None


def init_db():
    """Create all tables if they do not already exist."""
    conn = get_connection()
    cur = conn.cursor()

    cur.executescript("""
        CREATE TABLE IF NOT EXISTS system_metric (
            id               INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp        REAL    NOT NULL,
            cpu_percent      REAL,
            cpu_user         REAL,
            cpu_system       REAL,
            cpu_iowait       REAL,
            ram_used         INTEGER,
            ram_available    INTEGER,
            ram_percent      REAL,
            disk_read_bytes  INTEGER,
            disk_write_bytes INTEGER,
            network_sent_bytes INTEGER,
            network_recv_bytes INTEGER,
            is_demo          INTEGER DEFAULT 0
        );

        CREATE INDEX IF NOT EXISTS idx_sm_timestamp ON system_metric(timestamp);

        CREATE TABLE IF NOT EXISTS process_snapshot (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp       REAL    NOT NULL,
            pid             INTEGER NOT NULL,
            name            TEXT,
            cpu_percent     REAL,
            memory_percent  REAL,
            memory_bytes    INTEGER,
            threads         INTEGER,
            io_read_bytes   INTEGER,
            io_write_bytes  INTEGER,
            is_demo         INTEGER DEFAULT 0
        );

        CREATE INDEX IF NOT EXISTS idx_ps_timestamp ON process_snapshot(timestamp);
        CREATE INDEX IF NOT EXISTS idx_ps_pid       ON process_snapshot(pid);
        CREATE INDEX IF NOT EXISTS idx_ps_pid_timestamp ON process_snapshot(pid, timestamp);
        CREATE INDEX IF NOT EXISTS idx_ps_ts_pid ON process_snapshot(timestamp, pid);

        CREATE TABLE IF NOT EXISTS application_lifecycle_event (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp       REAL NOT NULL,
            application_id  TEXT NOT NULL,
            display_name    TEXT NOT NULL,
            process_name    TEXT NOT NULL,
            pid             INTEGER,
            evidence_json   TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_ale_timestamp ON application_lifecycle_event(timestamp);

        CREATE TABLE IF NOT EXISTS browser_tab_event (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp       REAL NOT NULL,
            browser         TEXT NOT NULL,
            title           TEXT NOT NULL,
            action          TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_bte_timestamp ON browser_tab_event(timestamp);

        CREATE TABLE IF NOT EXISTS browser_tab_activity (
            tab_id          INTEGER PRIMARY KEY,
            window_id       INTEGER NOT NULL,
            browser         TEXT NOT NULL,
            title           TEXT NOT NULL,
            last_active_at  REAL NOT NULL,
            is_active       INTEGER NOT NULL DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS application_activity (
            application_id       TEXT PRIMARY KEY,
            display_name          TEXT NOT NULL,
            last_foreground_at    REAL NOT NULL
        );

        CREATE TABLE IF NOT EXISTS diagnosis_event (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            start_time      REAL    NOT NULL,
            end_time        REAL,
            severity        TEXT,
            probable_cause  TEXT,
            primary_process TEXT,
            evidence_json   TEXT,
            status          TEXT    DEFAULT 'active',
            created_at      REAL    NOT NULL,
            is_demo         INTEGER DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS simulation_run (
            simulation_id     TEXT PRIMARY KEY,
            scenario          TEXT NOT NULL,
            start_time        REAL NOT NULL,
            end_time          REAL,
            samples_generated INTEGER DEFAULT 0,
            detection_stage   TEXT,
            diagnosis         TEXT,
            severity          TEXT,
            evidence          TEXT,
            status            TEXT
        );

        CREATE TABLE IF NOT EXISTS baseline_statistics (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            metric_name     TEXT    NOT NULL,
            window_start    REAL    NOT NULL,
            window_end      REAL    NOT NULL,
            mean            REAL,
            standard_deviation REAL,
            percentile_50   REAL,
            percentile_90   REAL,
            percentile_95   REAL,
            percentile_99   REAL,
            trend_slope     REAL
        );

        CREATE INDEX IF NOT EXISTS idx_bs_metric ON baseline_statistics(metric_name);

        CREATE TABLE IF NOT EXISTS app_settings (
            key   TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );

        INSERT OR IGNORE INTO app_settings (key, value) VALUES
            ('sampling_interval',   '3'),
            ('rolling_window',      '300'),
            ('zscore_threshold',    '2.0'),
            ('persistence_n',       '4'),
            ('percentile_threshold','95'),
            ('idle_suggestion_threshold_minutes', '5'),
            -- Phase 4 ML settings. Deliberately stored in the same KV table as
            -- the Phase 3 settings rather than a new one, so there is a single
            -- place settings live. Note there is no separate ML "idle
            -- duration": idle_suggestion_threshold_minutes above already owns
            -- that concept and is reused, rather than adding a second,
            -- competing idle threshold.
            ('ml_enabled', '1'),
            ('ml_adaptive_thresholds_enabled', '1'),
            ('ml_forecast_horizon_minutes', '10'),
            ('ml_retrain_frequency_hours', '24'),
            ('ml_excluded_applications', '[]');

        -- Phase 4: ML model lifecycle registry (one row per named model, e.g.
        -- the Isolation Forest anomaly model). Overwritten in place on retrain;
        -- model_manager.py is the only writer.
        CREATE TABLE IF NOT EXISTS ml_model_metadata (
            model_name            TEXT PRIMARY KEY,
            version               TEXT NOT NULL,
            algorithm             TEXT NOT NULL,
            trained_at            REAL NOT NULL,
            training_sample_count INTEGER,
            feature_list_json     TEXT NOT NULL,
            status                TEXT NOT NULL,
            artifact_path         TEXT NOT NULL,
            extra_json            TEXT
        );

        -- Phase 4: ML-detected anomalies, kept separate from diagnosis_event so
        -- Rules A-E's existing shape (and everything that already parses it) is
        -- left untouched. Only is_anomaly=True samples are persisted here, not
        -- every scored sample, to avoid repeating process_snapshot's old
        -- unbounded-growth problem.
        CREATE TABLE IF NOT EXISTS ml_anomaly (
            id                         INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp                  REAL NOT NULL,
            is_demo                    INTEGER DEFAULT 0,
            anomaly_score              REAL NOT NULL,
            severity                   TEXT NOT NULL,
            contributing_features_json TEXT NOT NULL,
            resource                   TEXT,
            pid                        INTEGER,
            model_version              TEXT,
            -- Set by the intelligence-fusion layer: what else corroborated
            -- this ML signal, and the statistical event it was fused with.
            -- A lone ML prediction is never escalated on its own.
            fused_with_event_id        INTEGER,
            fused_severity             TEXT,
            corroborating_sources_json TEXT
        );

        CREATE INDEX IF NOT EXISTS idx_ml_anomaly_timestamp ON ml_anomaly(timestamp);

        -- Phase 4: learned per-metric baselines, pending + applied. A row is
        -- never overwritten in place; status moves proposed -> approved/rejected,
        -- and approving a new proposal marks the old approved row superseded -
        -- so the full history of threshold changes stays queryable (spec:
        -- "Record threshold changes").
        CREATE TABLE IF NOT EXISTS adaptive_threshold (
            id                  INTEGER PRIMARY KEY AUTOINCREMENT,
            metric_name         TEXT NOT NULL,
            computed_at         REAL NOT NULL,
            normal_low          REAL,
            normal_high         REAL,
            warning_threshold   REAL,
            critical_threshold  REAL,
            confidence          REAL,
            sample_count        INTEGER,
            supporting_stats_json TEXT,
            shift_warning       TEXT,
            status              TEXT NOT NULL DEFAULT 'proposed',
            applied_at          REAL
        );

        CREATE INDEX IF NOT EXISTS idx_adaptive_threshold_metric_status
            ON adaptive_threshold(metric_name, status);

        -- Phase 4: forecast records. actual_value starts NULL and is backfilled
        -- once the horizon has passed (ml/prediction_engine.py's
        -- backfill_actuals()), so forecast accuracy can later be reported
        -- honestly instead of just trusting the predictions themselves.
        CREATE TABLE IF NOT EXISTS ml_prediction (
            id                 INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp          REAL NOT NULL,
            metric_name        TEXT NOT NULL,
            horizon_minutes    INTEGER NOT NULL,
            predicted_value    REAL NOT NULL,
            confidence_low     REAL,
            confidence_high    REAL,
            actual_value       REAL
        );

        CREATE INDEX IF NOT EXISTS idx_ml_prediction_metric_timestamp
            ON ml_prediction(metric_name, timestamp);
        CREATE INDEX IF NOT EXISTS idx_ml_prediction_pending_backfill
            ON ml_prediction(actual_value, timestamp);

        -- Phase 4: ML-scored application review recommendations (Capability 4).
        -- One row per application_id is kept "live" at a time: a still-pending
        -- recommendation is refreshed in place (same row) each analysis pass,
        -- mirroring services/pipeline.py's open-vs-update-existing-incident
        -- pattern, rather than inserting a fresh row every cycle. status maps
        -- directly to the 4 actions the spec names: accepted (Allow Closure),
        -- kept_open (Keep Open), snoozed (Remind Me Later), never_suggest
        -- (Never Suggest Again).
        CREATE TABLE IF NOT EXISTS application_recommendation (
            id                  INTEGER PRIMARY KEY AUTOINCREMENT,
            application_id      TEXT NOT NULL,
            pid                 INTEGER,
            process_create_time REAL,
            display_name        TEXT,
            review_score        REAL NOT NULL,
            reasoning_json      TEXT NOT NULL,
            safety_tier         TEXT,
            status              TEXT NOT NULL DEFAULT 'pending',
            created_at          REAL NOT NULL,
            resolved_at         REAL,
            snooze_until        REAL
        );

        CREATE INDEX IF NOT EXISTS idx_app_rec_application_created
            ON application_recommendation(application_id, created_at);

        -- Phase 4: audit trail for every closure request, including refusals.
        -- revalidation_json holds the full per-check policy audit from
        -- services/closure_policy.py, so any outcome can be explained after
        -- the fact. resource_before/after_json are real measurements - the
        -- spec only permits claiming an improvement that was actually measured.
        CREATE TABLE IF NOT EXISTS application_action_request (
            id                   INTEGER PRIMARY KEY AUTOINCREMENT,
            recommendation_id    INTEGER,
            application_id       TEXT,
            pid                  INTEGER,
            process_name         TEXT,
            display_name         TEXT,
            requested_at         REAL NOT NULL,
            approved_at          REAL,
            approval_source      TEXT,
            revalidation_json    TEXT,
            method               TEXT,
            result               TEXT NOT NULL,
            detail               TEXT,
            resource_before_json TEXT,
            resource_after_json  TEXT,
            completed_at         REAL
        );

        CREATE INDEX IF NOT EXISTS idx_action_request_application
            ON application_action_request(application_id, requested_at);

        -- Phase 4: browser tab closure requests. Kept in its own table and its
        -- own service module because the spec requires browser tab management
        -- to stay separate from OS process management. The backend can only
        -- queue a request; the Chrome extension performs it via
        -- chrome.tabs.remove(), which needs no permission beyond the "tabs"
        -- permission the extension already declares.
        CREATE TABLE IF NOT EXISTS browser_tab_close_request (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            tab_id        INTEGER NOT NULL,
            browser       TEXT,
            title         TEXT,
            requested_at  REAL NOT NULL,
            status        TEXT NOT NULL DEFAULT 'pending',
            detail        TEXT,
            completed_at  REAL
        );

        CREATE INDEX IF NOT EXISTS idx_tab_close_request_status
            ON browser_tab_close_request(status, requested_at);

        -- Phase 4: user decisions on recommendations and thresholds
        -- (Capability 6). Deliberately holds ONLY user preference data.
        -- The spec requires three concepts stay separate, and they live in
        -- three different tables:
        --   model predictions   -> ml_anomaly / ml_prediction
        --   user preferences    -> this table
        --   actual outcomes     -> application_action_request
        -- A declined suggestion is a preference signal, never a label saying
        -- the underlying prediction was wrong.
        CREATE TABLE IF NOT EXISTS ml_feedback (
            id             INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp      REAL NOT NULL,
            target_type    TEXT NOT NULL,
            target_id      INTEGER,
            application_id TEXT,
            metric_name    TEXT,
            user_decision  TEXT NOT NULL,
            note           TEXT
        );

        CREATE INDEX IF NOT EXISTS idx_ml_feedback_application
            ON ml_feedback(application_id, timestamp);
        CREATE INDEX IF NOT EXISTS idx_ml_feedback_target
            ON ml_feedback(target_type, timestamp);

        -- Phase 4: explainable system health score over time, so the UI can
        -- show the current score, the previous one, and why it moved.
        -- deductions_json holds the named per-component deductions rather than
        -- just a number, because the spec requires the score be explainable.
        CREATE TABLE IF NOT EXISTS health_score_snapshot (
            id                        INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp                 REAL NOT NULL,
            is_demo                   INTEGER DEFAULT 0,
            score                     REAL NOT NULL,
            band                      TEXT NOT NULL,
            deductions_json           TEXT NOT NULL,
            contributing_resources_json TEXT,
            reason_for_change         TEXT
        );

        CREATE INDEX IF NOT EXISTS idx_health_score_timestamp
            ON health_score_snapshot(is_demo, timestamp);
    """)

    # Safe additive migrations for Phase 3 process columns
    for col_name, col_type in [
        ("ppid", "INTEGER"),
        ("status", "TEXT"),
        ("create_time", "REAL"),
        ("num_connections", "INTEGER"),
        ("application_id", "TEXT"),
        ("display_name", "TEXT"),
        ("identity_json", "TEXT"),
    ]:
        try:
            cur.execute(f"ALTER TABLE process_snapshot ADD COLUMN {col_name} {col_type}")
        except Exception:
            pass

    for col_name, col_type in [
        ("category", "TEXT"),
        ("application_id", "TEXT"),
        ("primary_display_name", "TEXT"),
        ("primary_pid", "INTEGER"),
        ("primary_process_name", "TEXT"),
        ("incident_key", "TEXT"),
    ]:
        try:
            cur.execute(f"ALTER TABLE diagnosis_event ADD COLUMN {col_name} {col_type}")
        except Exception:
            pass

    # Safe additive migration for the Phase 4 PID-reuse guard: a recommendation
    # must remember which process instance it referred to, so closure can refuse
    # a PID that has since been recycled into something else.
    try:
        cur.execute("ALTER TABLE application_recommendation ADD COLUMN process_create_time REAL")
    except Exception:
        pass

    # Safe additive migrations for the Phase 4 intelligence-fusion layer: an ML
    # anomaly records what corroborated it, and which statistical diagnosis
    # event (if any) it was fused with.
    for col_name, col_type in [
        ("fused_with_event_id", "INTEGER"),
        ("fused_severity", "TEXT"),
        ("corroborating_sources_json", "TEXT"),
    ]:
        try:
            cur.execute(f"ALTER TABLE ml_anomaly ADD COLUMN {col_name} {col_type}")
        except Exception:
            pass

    conn.commit()
    print(f"[DB] Initialized at {DB_PATH}")


def prune_old_snapshots(max_age_seconds: float = 7200):
    """
    Delete process_snapshots older than max_age_seconds (default 2 hours)
    to prevent unbounded database growth while preserving baseline analysis window.
    Also deletes old demo simulation records older than 30 minutes.
    """
    try:
        import time
        conn = get_connection()
        cutoff = time.time() - max_age_seconds
        conn.execute("DELETE FROM process_snapshot WHERE timestamp < ?", (cutoff,))
        demo_cutoff = time.time() - 1800
        conn.execute("DELETE FROM process_snapshot WHERE is_demo=1 AND timestamp < ?", (demo_cutoff,))
        conn.commit()
    except Exception as e:
        print(f"[DB] Prune error: {e}")


def get_setting(key: str, default=None):
    conn = get_connection()
    row = conn.execute("SELECT value FROM app_settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(key: str, value: str):
    conn = get_connection()
    conn.execute(
        "INSERT OR REPLACE INTO app_settings (key, value) VALUES (?,?)",
        (key, value)
    )
    conn.commit()
