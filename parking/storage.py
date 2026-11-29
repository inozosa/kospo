"""PostgreSQL storage for processed observations and operational records."""
from collections import deque
from datetime import timedelta
from threading import Lock

import pandas as pd


class ParkingStore:
    def __init__(self, dsn=None):
        self.dsn = dsn
        self.snapshots = deque(maxlen=100)
        self.lock = Lock()
        self.source = None

    def connect(self):
        import psycopg

        return psycopg.connect(self.dsn, connect_timeout=5)

    def initialize(self, history, source):
        if not self.dsn:
            return
        self.source = source
        with self.connect() as conn, conn.cursor() as cur:
            cur.execute("SELECT pg_advisory_xact_lock(900215)")
            cur.execute("CREATE TABLE IF NOT EXISTS parking_sources (source text PRIMARY KEY)")
            cur.execute("""CREATE TABLE IF NOT EXISTS parking_observations (
                source text NOT NULL, at timestamptz NOT NULL, gate text NOT NULL,
                entries integer NOT NULL, exits integer NOT NULL, remaining integer NOT NULL,
                PRIMARY KEY (source, at, gate))""")
            cur.execute("""CREATE TABLE IF NOT EXISTS parking_live (
                minute timestamptz PRIMARY KEY, observed_at timestamptz NOT NULL, total integer NOT NULL CHECK(total >= 0))""")
            cur.execute("""CREATE TABLE IF NOT EXISTS parking_scenarios (
                id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, created_at timestamptz NOT NULL DEFAULT now(),
                target_day date NOT NULL, inputs jsonb NOT NULL, comparison jsonb NOT NULL)""")
            cur.execute("""CREATE TABLE IF NOT EXISTS parking_forecast_comparison (
                capture_slot timestamptz NOT NULL, captured_at timestamptz NOT NULL, anchor_at timestamptz NOT NULL,
                target_at timestamptz NOT NULL, our_total integer NOT NULL, persistence integer NOT NULL,
                official_percent double precision, official_capacity integer, official_total integer,
                PRIMARY KEY (capture_slot, target_at), CHECK (target_at > captured_at))""")
            cur.execute("CREATE INDEX IF NOT EXISTS parking_live_observed_at ON parking_live(observed_at)")
            cur.execute("CREATE INDEX IF NOT EXISTS parking_comparison_target ON parking_forecast_comparison(target_at)")
            if history.demo:
                return
            cur.execute("INSERT INTO parking_sources VALUES (%s) ON CONFLICT DO NOTHING RETURNING source", (source,))
            if cur.fetchone() is None:
                return
            columns = ["gate", "entries", "exits", "remaining"]
            with cur.copy("COPY parking_observations (source, at, gate, entries, exits, remaining) FROM STDIN") as copy:
                for at, gate, entries, exits, remaining in history.frame[columns].itertuples():
                    copy.write_row((source, at, gate, int(entries), int(exits), int(remaining)))

    def observations(self, start, end):
        with self.connect() as conn:
            rows = conn.execute("""SELECT at, gate, entries, exits, remaining FROM parking_observations
                WHERE source = %s AND at >= %s AND at < %s ORDER BY at, gate""", (self.source, start, end)).fetchall()
        frame = pd.DataFrame(rows, columns=["time", "gate", "entries", "exits", "remaining"]).set_index("time")
        frame.index = pd.to_datetime(frame.index, utc=True).tz_convert("Asia/Seoul")
        return frame

    def record_live(self, minute, observed_at, total):
        if self.dsn:
            with self.connect() as conn:
                conn.execute("INSERT INTO parking_live VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
                             (minute, observed_at, total))
        else:
            with self.lock:
                if not any(row[0] == minute for row in self.snapshots):
                    self.snapshots.append((minute, observed_at, total))

    def recent_live(self, now):
        oldest = now - timedelta(minutes=90)
        if self.dsn:
            with self.connect() as conn:
                return conn.execute("SELECT observed_at, total FROM parking_live WHERE observed_at BETWEEN %s AND %s ORDER BY observed_at",
                                    (oldest, now)).fetchall()
        with self.lock:
            return sorted((observed, total) for _, observed, total in self.snapshots if oldest <= observed <= now)

    def record_scenario(self, day, inputs, results):
        if self.dsn:
            from psycopg.types.json import Jsonb

            with self.connect() as conn:
                conn.execute("INSERT INTO parking_scenarios (target_day, inputs, comparison) VALUES (%s, %s, %s)",
                             (day, Jsonb(inputs), Jsonb(results)))

    def record_comparison(self, rows):
        if self.dsn and rows:
            with self.connect() as conn, conn.cursor() as cur:
                cur.executemany("""INSERT INTO parking_forecast_comparison VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    ON CONFLICT (capture_slot, target_at) DO NOTHING""", rows)

    def forecast_comparisons(self, since, now):
        if not self.dsn:
            return []
        from psycopg.rows import dict_row

        with self.connect() as conn, conn.cursor(row_factory=dict_row) as cur:
            return cur.execute("""SELECT f.*, a.observed_at, a.total AS observed FROM parking_forecast_comparison f
                LEFT JOIN LATERAL (
                    SELECT observed_at, total FROM parking_live WHERE f.target_at <= %s - interval '2 minutes'
                    AND observed_at BETWEEN f.target_at - interval '2 minutes' AND f.target_at + interval '2 minutes'
                    ORDER BY abs(extract(epoch from (observed_at - f.target_at))), observed_at LIMIT 1
                ) a ON true WHERE f.captured_at >= %s ORDER BY f.captured_at DESC, f.target_at""", (now, since)).fetchall()
