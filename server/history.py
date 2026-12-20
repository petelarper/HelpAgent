"""Report history: samples every 5 minutes per device, plus open and cleared problems.

Times are epoch seconds. Each call opens its own connection, so the class is safe
to use from several request threads.
"""
import contextlib
import sqlite3
import time

SAMPLE_GAP = 300  # seconds between stored samples for one device
DAY = 86400

SCHEMA = [
    "CREATE TABLE IF NOT EXISTS samples (device TEXT, t INTEGER, disk_free_gb REAL, battery INTEGER,"
    " mem_used_pct INTEGER, cpu_load INTEGER, online INTEGER)",
    "CREATE INDEX IF NOT EXISTS samples_dev_t ON samples (device, t)",
    "CREATE TABLE IF NOT EXISTS events (device TEXT, at INTEGER, text TEXT, cleared_at INTEGER NULL)",
    "CREATE INDEX IF NOT EXISTS events_dev ON events (device, cleared_at)",
]


class History:
    def __init__(self, path):
        self.path = path
        with self._db() as db:
            db.execute("PRAGMA journal_mode=WAL")
            for stmt in SCHEMA:
                db.execute(stmt)

    @contextlib.contextmanager
    def _db(self):
        """Open a connection, commit on success, always close."""
        db = sqlite3.connect(self.path, timeout=10)
        try:
            yield db
            db.commit()
        finally:
            db.close()

    def _sample_due(self, db, device, now):
        """True when no sample for this device was stored in the last SAMPLE_GAP seconds."""
        row = db.execute("SELECT MAX(t) FROM samples WHERE device=?", (device,)).fetchone()
        return row[0] is None or now - row[0] >= SAMPLE_GAP

    def record(self, device, report, now=None):
        """Store a sample from a report (at most every 5 min) and update the problem events."""
        now = int(time.time() if now is None else now)
        with self._db() as db:
            if self._sample_due(db, device, now):
                db.execute(
                    "INSERT INTO samples VALUES (?,?,?,?,?,?,1)",
                    (device, now, report.get("disk_free_gb"), report.get("battery"),
                     report.get("mem_used_pct"), report.get("cpu_load")),
                )
            self._diff_events(db, device, report.get("problems") or [], now)

    def _diff_events(self, db, device, problems, now):
        """Open events for new problems; clear open events whose problem has gone."""
        open_rows = db.execute(
            "SELECT rowid, text FROM events WHERE device=? AND cleared_at IS NULL", (device,)
        ).fetchall()
        open_texts = {text for _, text in open_rows}
        for rowid, text in open_rows:
            if text not in problems:
                db.execute("UPDATE events SET cleared_at=? WHERE rowid=?", (now, rowid))
        for text in problems:
            if text not in open_texts:
                db.execute("INSERT INTO events VALUES (?,?,?,NULL)", (device, now, text))
                open_texts.add(text)

    def mark_offline(self, device, now=None):
        """Store an offline sample (online=0) at most every 5 min."""
        now = int(time.time() if now is None else now)
        with self._db() as db:
            if self._sample_due(db, device, now):
                db.execute(
                    "INSERT INTO samples VALUES (?,?,NULL,NULL,NULL,NULL,0)", (device, now)
                )

    def series(self, device, days=30, now=None):
        """Samples for the last `days` days, oldest first."""
        now = int(time.time() if now is None else now)
        with self._db() as db:
            rows = db.execute(
                "SELECT t, disk_free_gb, battery, mem_used_pct, cpu_load, online FROM samples"
                " WHERE device=? AND t>=? ORDER BY t ASC",
                (device, now - days * DAY),
            ).fetchall()
        keys = ("t", "disk_free_gb", "battery", "mem_used_pct", "cpu_load", "online")
        return [dict(zip(keys, row)) for row in rows]

    def events(self, device, limit=50):
        """Problem events for a device, newest first."""
        with self._db() as db:
            rows = db.execute(
                "SELECT at, text, cleared_at FROM events WHERE device=?"
                " ORDER BY at DESC, rowid DESC LIMIT ?",
                (device, limit),
            ).fetchall()
        return [{"at": at, "text": text, "cleared_at": cleared} for at, text, cleared in rows]

    def prune(self, now=None, days=90):
        """Delete samples older than `days` days and cleared events older than that too."""
        now = int(time.time() if now is None else now)
        cutoff = now - days * DAY
        with self._db() as db:
            db.execute("DELETE FROM samples WHERE t<?", (cutoff,))
            db.execute("DELETE FROM events WHERE cleared_at IS NOT NULL AND cleared_at<?", (cutoff,))

    def forget(self, device):
        """Delete all history for one device."""
        with self._db() as db:
            db.execute("DELETE FROM samples WHERE device=?", (device,))
            db.execute("DELETE FROM events WHERE device=?", (device,))
