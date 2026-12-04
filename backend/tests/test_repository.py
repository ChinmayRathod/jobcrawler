import sqlite3
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from jobcrawler.models import Job
from jobcrawler.repository import JobRepository


def sample_job(**overrides):
    return Job(**{
        "company": "microsoft", "job_id": "101", "title": "Engineer",
        "description": "Build services.", "job_url": "https://example.com/jobs/101",
        "locations": ["Hyderabad", "Bengaluru"], "insight_skills": ["Python"],
        "fetched_at": "2024-01-01T00:00:00+00:00", **overrides,
    })


class RepositoryTests(unittest.TestCase):
    def setUp(self):
        self.repository = JobRepository(":memory:")
        self.addCleanup(self.repository.close)

    def test_save_roundtrip_and_foreign_key(self):
        job = sample_job()
        saved = self.repository.save(job)
        self.assertEqual(self.repository.get(job.company, job.job_id), saved)
        row = self.repository.connection.execute("SELECT job_record_id FROM job_details").fetchone()
        self.assertEqual(row[0], saved.id)
        self.assertEqual(self.repository.connection.execute("PRAGMA foreign_keys").fetchone()[0], 1)

    def test_refresh_preserves_identity_and_first_seen_and_updates_details(self):
        original = sample_job()
        first = self.repository.save(original)
        updated = replace(original, description="Updated description", fetched_at="2024-02-01T00:00:00+00:00")
        second = self.repository.save(updated)
        self.assertEqual(first.id, second.id)
        self.assertEqual(self.repository.get("microsoft", "101").job, updated)
        row = self.repository.connection.execute("SELECT first_seen_at, last_seen_at FROM jobs").fetchone()
        self.assertEqual(tuple(row), (original.fetched_at, updated.fetched_at))
        self.assertEqual(self.repository.connection.execute("SELECT COUNT(*) FROM jobs").fetchone()[0], 1)
        self.assertEqual(self.repository.connection.execute("SELECT COUNT(*) FROM job_details").fetchone()[0], 1)

    def test_same_source_id_can_belong_to_different_companies(self):
        first = self.repository.save(sample_job())
        second = self.repository.save(sample_job(company="other"))
        self.assertNotEqual(first.id, second.id)
        self.assertEqual(self.repository.get("other", "101"), second)

    def test_new_flag_is_true_only_for_the_first_insert(self):
        first = self.repository.save(sample_job())
        second = self.repository.save(sample_job())
        other = self.repository.save(sample_job(company="other"))
        self.assertTrue(first.is_new)
        self.assertFalse(second.is_new)
        self.assertTrue(other.is_new)
        self.assertEqual(first.id, second.id)
        self.assertNotIn("is_new", first.to_dict())

    def test_failed_details_insert_rolls_back_identity_insert(self):
        self.repository.connection.execute("""
            CREATE TRIGGER reject_details BEFORE INSERT ON job_details
            BEGIN SELECT RAISE(ABORT, 'simulated failure'); END
        """)
        with self.assertRaises(sqlite3.IntegrityError):
            self.repository.save(sample_job())
        self.assertEqual(self.repository.connection.execute("SELECT COUNT(*) FROM jobs").fetchone()[0], 0)

    def test_failed_refresh_keeps_previous_details_and_last_seen(self):
        original = sample_job()
        saved = self.repository.save(original)
        self.repository.connection.execute("""
            CREATE TRIGGER reject_refresh BEFORE UPDATE ON job_details
            BEGIN SELECT RAISE(ABORT, 'simulated failure'); END
        """)
        with self.assertRaises(sqlite3.IntegrityError):
            self.repository.save(replace(original, fetched_at="2024-02-01T00:00:00+00:00"))
        self.assertEqual(self.repository.get("microsoft", "101"), saved)
        row = self.repository.connection.execute("SELECT last_seen_at FROM jobs").fetchone()
        self.assertEqual(row[0], original.fetched_at)

    def test_orphan_details_are_rejected(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.repository.connection.execute("""
                INSERT INTO job_details (job_record_id, title, description, job_url, locations, fetched_at)
                VALUES (999, 'Engineer', 'Build', 'https://example.com', '[]', '2024-01-01')
            """)

    def test_file_database_survives_reopening(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "nested" / "jobs.sqlite3"
            with JobRepository(path) as repository:
                saved = repository.save(sample_job(description="Unicode: \u6771\u4eac"))
            with JobRepository(path) as repository:
                self.assertEqual(repository.get("microsoft", "101"), saved)
                self.assertIsNone(repository.get("microsoft", "absent"))

    def test_applied_state_survives_refresh_and_is_reversible(self):
        original = sample_job()
        self.repository.save(original)
        self.assertTrue(self.repository.set_applied("microsoft", "101", True))
        applied_at = self.repository.state("microsoft", "101")["applied_at"]
        self.repository.set_applied("microsoft", "101", True)
        self.assertEqual(self.repository.state("microsoft", "101")["applied_at"], applied_at)
        self.repository.save(replace(original, description="Changed job", fetched_at="2024-03-01T00:00:00+00:00"))
        self.assertEqual(self.repository.list_jobs("microsoft"), [])
        self.assertEqual(len(self.repository.list_jobs("microsoft", applied=True)), 1)
        self.assertEqual(self.repository.state("microsoft", "101")["applied_at"], applied_at)
        self.repository.set_applied("microsoft", "101", False)
        self.assertEqual(len(self.repository.list_jobs("microsoft")), 1)
        self.assertFalse(self.repository.set_applied("microsoft", "missing", True))

    def test_local_update_date_ignores_unchanged_recrawls_and_insights(self):
        original = sample_job()
        self.repository.save(original)
        self.repository.save(replace(original, fetched_at="2024-02-01T00:00:00+00:00", insight_skills=None))
        self.assertEqual(self.repository.state("microsoft", "101")["updated_at"], original.fetched_at)
        updated = replace(original, description="New responsibilities", fetched_at="2024-03-01T00:00:00+00:00")
        self.repository.save(updated)
        self.assertEqual(self.repository.state("microsoft", "101")["updated_at"], updated.fetched_at)

    def test_date_sorting_uses_instants_and_keeps_unknown_dates_last(self):
        self.repository.save(sample_job(job_id="later", posted_at="2024-01-02T00:00:00+00:00"))
        self.repository.save(sample_job(job_id="earlier", posted_at="2024-01-02T01:00:00+05:30"))
        self.repository.save(sample_job(job_id="unknown", posted_at=None))
        self.assertEqual([job["job_id"] for job in self.repository.list_jobs(sort="posted_desc")], ["later", "earlier", "unknown"])
        self.assertEqual([job["job_id"] for job in self.repository.list_jobs(sort="posted_asc")], ["earlier", "later", "unknown"])
        self.repository.save(sample_job(job_id="earlier", fetched_at="2024-04-01T00:00:00+00:00", description="Updated"))
        self.assertEqual(self.repository.list_jobs(sort="updated_desc")[0]["job_id"], "earlier")

    def test_all_companies_keep_applied_status_separate_for_same_source_id(self):
        self.repository.save(sample_job())
        self.repository.save(sample_job(company="other"))
        self.repository.set_applied("microsoft", "101", True)
        self.assertEqual([job["company"] for job in self.repository.list_jobs()], ["other"])
        self.assertEqual([job["company"] for job in self.repository.list_jobs(applied=True)], ["microsoft"])

    def test_legacy_database_migrates_without_losing_jobs(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "legacy.sqlite3"
            with JobRepository(path) as repository:
                saved = repository.save(sample_job())
                repository.connection.execute("DROP TABLE job_state")
            with JobRepository(path) as repository:
                self.assertEqual(repository.get("microsoft", "101"), saved)
                self.assertEqual(repository.list_jobs()[0]["updated_at"], saved.job.fetched_at)
                repository.set_applied("microsoft", "101", True)
            with JobRepository(path) as repository:
                self.assertEqual(len(repository.list_jobs(applied=True)), 1)


if __name__ == "__main__":
    unittest.main()
