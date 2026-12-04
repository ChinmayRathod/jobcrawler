"""Retire local history without deleting active work or delivery keys."""

import logging
import sqlite3
from datetime import datetime, time, timedelta, timezone

from .dates import INDIA

logger = logging.getLogger(__name__)
RETENTION_DATES = 30
BATCH_SIZE = 100

_CHECK_GROUPS = """
SELECT root.id FROM checks AS root
WHERE root.parent_id IS NULL AND root.status != 'running'
  AND julianday(root.finished_at) < julianday(:cutoff)
  AND NOT EXISTS (
    SELECT 1 FROM checks AS member
    WHERE (member.id = root.id OR member.parent_id = root.id)
      AND (
        member.status = 'running' OR member.finished_at IS NULL
        OR julianday(member.finished_at) >= julianday(:cutoff)
        OR julianday(json_extract(member.summary, '$.retry_at')) > julianday(:now)
        OR member.id = (SELECT current_check_id FROM alert_settings WHERE id = 1)
        OR EXISTS (SELECT 1 FROM crawl_observations WHERE check_id = member.id)
      )
  )
ORDER BY julianday(root.finished_at)
LIMIT :batch
"""


def retention_cutoff(now):
    oldest_date = now.astimezone(INDIA).date() - timedelta(days=RETENTION_DATES - 1)
    return datetime.combine(oldest_date, time.min, INDIA).astimezone(timezone.utc)


class HistoryRetention:
    def __init__(self, connection):
        self.connection = connection
        self.completed_date = None

    def run_if_due(self, now):
        local_date = now.astimezone(INDIA).date()
        if self.completed_date is not None and local_date <= self.completed_date:
            return
        cutoff = retention_cutoff(now)
        options = {"cutoff": cutoff.isoformat(), "now": now.isoformat(), "batch": BATCH_SIZE}
        try:
            counts = self._prune_batch(options)
        except sqlite3.Error as error:
            logger.warning("retention.failed error_type=%s", type(error).__name__)
            return
        checks, deliveries, events, full_batch = counts
        if checks or deliveries or events:
            logger.info("retention.pruned checks=%d deliveries=%d cancelled_events=%d", checks, deliveries, events)
        if not full_batch:
            self.completed_date = local_date
        return full_batch

    def _prune_batch(self, options):
        with self.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            groups = [row[0] for row in connection.execute(_CHECK_GROUPS, options)]
            checks = 0
            for group in groups:
                checks += connection.execute("DELETE FROM checks WHERE parent_id = ?", (group,)).rowcount
                checks += connection.execute("DELETE FROM checks WHERE id = ?", (group,)).rowcount

            deliveries = [row[0] for row in connection.execute("""
                SELECT id FROM alert_deliveries
                WHERE status != 'sending' AND julianday(created_at) < julianday(:cutoff)
                ORDER BY julianday(created_at), id LIMIT :batch
            """, options)]
            events = 0
            for delivery in deliveries:
                events += connection.execute("""
                    UPDATE alert_events SET status = 'cancelled'
                    WHERE delivery_id = ? AND status = 'pending'
                """, (delivery,)).rowcount
                connection.execute("UPDATE alert_events SET delivery_id = NULL WHERE delivery_id = ?", (delivery,))
                connection.execute("DELETE FROM alert_deliveries WHERE id = ?", (delivery,))

            loose_events = connection.execute("""
                UPDATE alert_events SET status = 'cancelled'
                WHERE id IN (
                    SELECT id FROM alert_events
                    WHERE delivery_id IS NULL AND status = 'pending'
                      AND julianday(queued_at) < julianday(:cutoff)
                    ORDER BY julianday(queued_at), id LIMIT :batch
                )
            """, options).rowcount
        full_batch = BATCH_SIZE in (len(groups), len(deliveries), loose_events)
        return checks, len(deliveries), events + loose_events, full_batch
