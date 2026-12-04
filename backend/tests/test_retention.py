"""SQLite retention and durable alert key regressions."""

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock

from jobcrawler.alerts import AlertManager
from jobcrawler.checks import CheckRunner
from jobcrawler.models import Job, SearchRequest
from jobcrawler.repository import JobRepository
from jobcrawler.retention import retention_cutoff

NOW = datetime(2026, 12, 5, 0, tzinfo=timezone.utc)


class RetentionTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.database = Path(directory.name) / "jobs.sqlite3"
        self.runner = CheckRunner(self.database, {"microsoft": object})
        self.addCleanup(self.runner.close)
        self.now = NOW
        self.telegram = Mock()
        self.manager = AlertManager(
            self.database, self.runner, clock=lambda: self.now, tokens=Mock(), telegram=self.telegram,
        )
        self.addCleanup(self.manager.close)
        self.cutoff = retention_cutoff(NOW)
        self.old = self.cutoff - timedelta(seconds=1)

    def add_check(self, when, *, parent=None, status="complete"):
        company = "all" if parent is None else "microsoft"
        check_id = self.runner._create(company, SearchRequest(), parent_id=parent)
        with self.manager.connection() as db:
            db.execute("UPDATE checks SET status = ?, finished_at = ? WHERE id = ?",
                       (status, when.isoformat(), check_id))
        return check_id

    def test_startup_and_india_midnight_expire_only_old_terminal_groups(self):
        self.assertEqual(self.cutoff, datetime(2026, 11, 5, 18, 30, tzinfo=timezone.utc))
        old_parent = self.add_check(self.old)
        old_child = self.add_check(self.old, parent=old_parent)
        boundary = self.add_check(self.cutoff)
        active = self.add_check(self.old, status="running")
        observed = self.add_check(self.old)
        observed_child = self.add_check(self.old, parent=observed)
        scheduler_current = self.add_check(self.old)
        with self.manager.connection() as db:
            db.execute("INSERT INTO crawl_observations VALUES (1, ?, 1, 1, '2026-11-01', '{}')", (observed_child,))
            db.execute("UPDATE alert_settings SET current_check_id = ?", (scheduler_current,))

        self.manager.prune_startup_history()
        for check_id in (old_parent, old_child):
            self.assertIsNone(self.runner.get(check_id))
        for check_id in (boundary, active, observed, observed_child, scheduler_current):
            self.assertIsNotNone(self.runner.get(check_id))
        with self.manager.connection() as db:
            db.execute("DELETE FROM crawl_observations")
            db.execute("UPDATE alert_settings SET current_check_id = NULL")
        self.now = datetime(2026, 12, 5, 18, 29, 59, tzinfo=timezone.utc)
        self.manager.tick()
        self.assertIsNotNone(self.runner.get(boundary))
        self.now += timedelta(seconds=1)
        self.manager.tick()
        for check_id in (boundary, observed, observed_child, scheduler_current):
            self.assertIsNone(self.runner.get(check_id))
        self.assertIsNotNone(self.runner.get(active))

    def test_delivery_retirement_preserves_keys_jobs_and_monotonic_ids(self):
        with JobRepository(self.database) as repository:
            saved = repository.save(Job("microsoft", "one", "Engineer", "Build things", "https://example.test/job"))
            repository.set_applied("microsoft", "one", True)
        with self.manager.connection() as db:
            state = self.manager._settings(db)
            ids = {}
            for status in ("sent", "retry", "pending", "uncertain", "sending"):
                delivery_id = self.manager._create_delivery(db, state, self.old, "old")
                db.execute("UPDATE alert_deliveries SET status = ? WHERE id = ?", (status, delivery_id))
                ids[status] = delivery_id
            db.execute("INSERT INTO alert_seen(job_record_id) VALUES (?)", (saved.id,))
            db.executemany("""INSERT INTO alert_events
                (job_record_id, version, reason, revision, queued_at, status, delivery_id)
                VALUES (?, ?, 'new', 1, ?, ?, ?)""", [
                    (saved.id, "published", self.old.isoformat(), "sent", ids["sent"]),
                    (saved.id, "2026-11-05", self.old.isoformat(), "pending", ids["uncertain"]),
                    (saved.id, "2026-11-04", self.old.isoformat(), "pending", None),
                ])

        self.manager.prune_startup_history()
        with self.manager.connection() as db:
            self.assertEqual([row[0] for row in db.execute("SELECT id FROM alert_deliveries")], [ids["sending"]])
            self.assertEqual([tuple(row) for row in db.execute("SELECT status, delivery_id FROM alert_events ORDER BY id")],
                             [("sent", None), ("cancelled", None), ("cancelled", None)])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM alert_seen").fetchone()[0], 1)
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
        with JobRepository(self.database) as repository:
            self.assertTrue(repository.state("microsoft", "one")["applied_at"])

        with self.assertRaises(ValueError):
            self.manager.retry(ids["uncertain"], allow_duplicate=True)
        # A restart recovers an interrupted send as uncertain before pruning.
        restarted = AlertManager(self.database, self.runner, clock=lambda: self.now, tokens=Mock(), telegram=self.telegram)
        self.addCleanup(restarted.close)
        restarted.prune_startup_history()
        with restarted.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM alert_deliveries").fetchone()[0], 0)
            new_id = restarted._create_delivery(db, restarted._settings(db), NOW, "new")
            self.assertGreater(new_id, max(ids.values()))
            db.execute("""INSERT OR IGNORE INTO alert_events
                (job_record_id, version, reason, revision, queued_at)
                VALUES (?, 'published', 'new', 1, ?)""", (saved.id, NOW.isoformat()))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM alert_events").fetchone()[0], 3)
        self.telegram.send.assert_not_called()

    def test_failed_transaction_retries_on_same_date(self):
        check_id = self.add_check(self.old)
        with self.manager.connection() as db:
            db.execute("""CREATE TRIGGER retention_failure BEFORE DELETE ON checks
                BEGIN SELECT RAISE(ABORT, 'test failure'); END""")
        self.manager.prune_startup_history()
        self.assertIsNotNone(self.runner.get(check_id))
        with self.manager.connection() as db:
            db.execute("DROP TRIGGER retention_failure")
        self.manager.prune_startup_history()
        self.assertIsNone(self.runner.get(check_id))
