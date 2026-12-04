"""Offline scheduling, outbox, and Telegram transport regression tests."""

import json
import os
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

import requests

from jobcrawler.alerts import AlertManager
from jobcrawler.checks import CheckUnavailable
from jobcrawler.models import Job
from jobcrawler.repository import JobRepository
from jobcrawler.telegram import TelegramClient, TelegramError
from jobcrawler.telegram_token import TokenStore
from jobcrawler.web import create_app

TOKEN = '12345:' + 'a' * 35
NOW = datetime(2026, 9, 22, 7, tzinfo=timezone.utc)


class MemoryTokens:
    source = None
    value = None

    def get(self):
        return self.value

    def save(self, value):
        self.value = value
        self.source = 'local'


class FakeTelegram:
    def __init__(self):
        self.sent = []
        self.failure = None

    def send(self, token, chat_id, text):
        if self.failure:
            raise self.failure
        self.sent.append((chat_id, text))
        return len(self.sent)

    def chats(self, token):
        return [{'id': '123', 'label': 'My chat'}]


class FakeRunner:
    providers = {'microsoft': object, 'amazon': object}

    def __init__(self):
        self.checks = {}
        self.requests = []
        self.manual_active = False

    def active(self):
        return self.manual_active or next((row for row in self.checks.values() if row['status'] == 'running'), None)

    def get(self, key):
        return self.checks.get(key)

    def start(self, company, request, **kwargs):
        if self.active():
            raise CheckUnavailable('Busy')
        self.requests.append((company, request, kwargs))
        key = str(len(self.requests))
        self.checks[key] = {'id': key, 'status': 'running', 'saved_jobs': [],
                            'since_date': request.since_date, 'errors': []}
        return self.checks[key]


class AlertTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.database = Path(directory.name) / 'jobs.sqlite3'
        with JobRepository(self.database):
            pass
        self.runner = FakeRunner()
        self.telegram = FakeTelegram()
        self.tokens = MemoryTokens()
        self.now = NOW
        self.manager = AlertManager(self.database, self.runner, telegram=self.telegram,
                                    tokens=self.tokens, clock=lambda: self.now)
        self.addCleanup(self.manager.close)

    def job(self, key='1', **changes):
        return Job(company='microsoft', job_id=key, title='Software Engineer', description='Build things',
                   job_url='https://example.com/jobs/' + key, posted_on='2026-09-22', **changes)

    def save_job(self, job, applied=False):
        with JobRepository(self.database) as repository:
            saved = repository.save(job)
            if applied:
                repository.set_applied(job.company, job.job_id, True)
            return saved

    def enable(self, **changes):
        self.manager.save({'enabled': True, 'bot_token': TOKEN, 'chat_id': '123', **changes})

    def finish(self, jobs, status='complete', errors=None):
        state = self.manager.status()
        if not state['current_check_id']:
            self.manager.request_check()
            self.manager.tick()
        state = self.manager.status()
        for job in jobs:
            self.save_job(job)
        self.runner.checks[state['current_check_id']].update(
            status=status, saved_jobs=[{'company': job.company, 'job_id': job.job_id} for job in jobs], errors=errors or [])
        self.manager.tick()

    def test_baseline_new_job_and_identical_crawls_never_repeat(self):
        old = self.job('old')
        self.save_job(old)
        self.enable()
        self.finish([old, self.job()])
        self.assertEqual(len(self.telegram.sent), 1)
        self.assertNotIn('/old', self.telegram.sent[0][1])
        self.finish([old, self.job()])
        self.assertEqual(len(self.telegram.sent), 1)
        self.assertEqual(self.manager.status()['last_check_status'], 'complete')
        self.assertIsNotNone(self.manager.status()['last_success_at'])
        self.assertEqual(self.manager.status()['history'][0]['status'], 'sent')

    def test_advancing_employer_updates_once_and_ignore_regressions(self):
        job = replace(self.job(), posted_on='2026-08-01', employer_updated_on='2026-09-20')
        self.save_job(job)
        self.enable()
        updated = replace(job, employer_updated_on='2026-09-21')
        self.finish([updated])
        self.finish([updated])
        self.finish([job])
        self.finish([updated])
        self.assertEqual(len(self.telegram.sent), 1)
        self.assertIn('EMPLOYER UPDATE', self.telegram.sent[0][1])
        self.finish([replace(job, employer_updated_on='2026-09-22')])
        self.assertEqual(len(self.telegram.sent), 2)

    def test_eligibility_includes_undated_and_excludes_applied_old_and_future(self):
        self.enable()
        jobs = [replace(self.job('applied'), posted_on=None), replace(self.job('undated'), posted_on=None),
                replace(self.job('older'), posted_on='2026-09-20'),
                replace(self.job('future'), posted_on='2026-09-23')]
        self.save_job(jobs[0], applied=True)
        self.finish(jobs)
        self.assertEqual(len(self.telegram.sent), 1)
        message = self.telegram.sent[0][1]
        self.assertIn("/undated", message)
        self.assertIn("Posted: unavailable", message)
        for key in ("applied", "older", "future"):
            self.assertNotIn("/" + key, message)
        self.finish(jobs)
        self.assertEqual(len(self.telegram.sent), 1)

    def test_local_content_change_is_not_an_employer_update(self):
        job = self.job()
        self.save_job(job)
        self.enable()
        self.finish([replace(job, title='New title', description='Revised content')])
        self.assertFalse(self.telegram.sent)

    def test_missing_date_becoming_known_is_not_a_new_discovery(self):
        self.enable()
        self.finish([replace(self.job(), posted_on=None)])
        self.finish([self.job()])
        self.assertEqual(len(self.telegram.sent), 1)

    def test_old_update_does_not_qualify_only_because_posting_is_recent(self):
        self.save_job(self.job())
        self.enable()
        self.finish([replace(self.job(), employer_updated_on='2026-09-01')])
        self.assertFalse(self.telegram.sent)

    def test_future_update_qualifies_only_when_its_time_arrives(self):
        job = replace(self.job(), posted_on='2026-08-01', employer_updated_at='2026-09-22T08:00:00Z')
        self.enable()
        self.finish([job])
        self.assertFalse(self.telegram.sent)
        self.now += timedelta(hours=2)
        self.finish([job])
        self.assertEqual(len(self.telegram.sent), 1)

    def test_restart_after_snapshot_saved_still_detects_update(self):
        job = self.job(employer_updated_on='2026-09-20')
        self.save_job(job)
        self.enable()
        self.manager.tick()
        updated = replace(job, employer_updated_on='2026-09-22')
        self.save_job(updated)
        check = self.runner.checks[self.manager.status()['current_check_id']]
        check.update(status='complete', saved_jobs=[{'company': 'microsoft', 'job_id': '1'}])
        restarted = AlertManager(self.database, self.runner, telegram=self.telegram, tokens=self.tokens, clock=lambda: self.now)
        restarted.tick()
        restarted.tick()
        self.assertEqual(len(self.telegram.sent), 1)

    def test_schedule_is_bounded_nonoverlapping_and_recalculates_india_yesterday(self):
        self.enable(companies=['amazon', 'microsoft'], max_jobs=7, query='Python', location='Pune')
        self.runner.manual_active = True
        self.manager.tick()
        self.assertFalse(self.runner.requests)
        self.runner.manual_active = False
        self.now = datetime(2026, 12, 31, 19, tzinfo=timezone.utc)  # Jan 1 in India
        self.manager.tick()
        _, request, options = self.runner.requests[0]
        self.assertEqual(request.since_date, '2026-12-31')
        self.assertEqual((request.query, request.location, request.max_jobs), ('Python', 'Pune', 7))
        self.assertEqual(options, {'companies': ['amazon', 'microsoft'], 'trigger': 'alerts'})
        self.now += timedelta(minutes=30)
        self.manager.tick()
        self.assertEqual(len(self.runner.requests), 1)
        self.runner.checks['1']['status'] = 'complete'
        self.manager.tick()
        self.assertEqual(len(self.runner.requests), 2)  # One attempt, not three catch-up runs

    def test_rate_limit_backoff_then_success_and_no_duplicate(self):
        self.enable()
        self.telegram.failure = TelegramError('Rate limited', retryable=True, retry_after=120)
        self.finish([self.job()])
        delivery = self.manager.status()['history'][0]
        self.assertEqual((delivery['status'], delivery['attempts']), ('retry', 1))
        self.now += timedelta(seconds=119)
        self.manager.tick()
        self.assertEqual(self.manager.status()['history'][0]['attempts'], 1)
        self.telegram.failure = None
        self.now += timedelta(seconds=1)
        self.manager.tick()
        self.manager.tick()
        self.assertEqual(len(self.telegram.sent), 1)
        self.assertEqual(self.manager.status()['history'][0]['attempts'], 2)

    def test_retry_stops_after_five_attempts(self):
        self.enable()
        self.telegram.failure = TelegramError('Temporary failure', retryable=True)
        self.finish([self.job()])
        for _ in range(4):
            self.now += timedelta(hours=1)
            self.manager.tick()
        delivery = self.manager.status()['history'][0]
        self.assertEqual((delivery['status'], delivery['attempts']), ('failed', 5))

    def test_applied_before_retry_is_cancelled(self):
        self.enable()
        self.telegram.failure = TelegramError('Retry', retryable=True)
        self.finish([self.job()])
        self.save_job(self.job(), applied=True)
        self.telegram.failure = None
        self.now += timedelta(minutes=2)
        self.manager.tick()
        self.assertFalse(self.telegram.sent)
        self.assertEqual(self.manager.status()['history'][0]['status'], 'cancelled')

    def test_expired_job_is_not_delivered_after_long_outage(self):
        self.enable()
        self.telegram.failure = TelegramError('Retry', retryable=True)
        self.finish([self.job()])
        self.telegram.failure = None
        self.now += timedelta(days=3)
        self.manager.tick()
        self.assertFalse(self.telegram.sent)
        self.assertEqual(self.manager.status()['history'][0]['status'], 'cancelled')

    def test_uncertain_delivery_requires_explicit_retry(self):
        self.enable()
        self.telegram.failure = TelegramError('Check chat', uncertain=True)
        self.finish([self.job()])
        delivery = self.manager.status()['history'][0]
        self.now += timedelta(minutes=5)
        self.manager.tick()
        self.assertEqual(self.manager.status()['history'][0]['attempts'], 1)
        with self.assertRaisesRegex(ValueError, 'duplicate'):
            self.manager.retry(delivery['id'])
        self.telegram.failure = None
        self.manager.retry(delivery['id'], allow_duplicate=True)
        self.manager.tick()
        self.assertEqual(len(self.telegram.sent), 1)
        with self.assertRaises(ValueError):
            self.manager.retry(delivery['id'], allow_duplicate=True)

    def test_crash_during_send_becomes_uncertain(self):
        self.manager.save({'bot_token': TOKEN, 'chat_id': '123'})
        self.manager.test_message()
        with self.manager.connection() as connection:
            connection.execute("UPDATE alert_deliveries SET status = 'sending'")
        restarted = AlertManager(self.database, self.runner, telegram=self.telegram, tokens=self.tokens, clock=lambda: self.now)
        restarted.tick()
        self.assertEqual(restarted.status()['history'][0]['status'], 'uncertain')
        self.assertFalse(self.telegram.sent)

    def test_config_edit_cancels_pending_old_search_and_persists(self):
        self.enable()
        self.telegram.failure = TelegramError('Retry', retryable=True)
        self.finish([self.job()])
        self.manager.save({'query': 'Backend Python', 'max_jobs': 12, 'companies': ['amazon']})
        self.assertEqual(self.manager.status()['history'][0]['status'], 'cancelled')
        restarted = AlertManager(self.database, self.runner, telegram=self.telegram, tokens=self.tokens)
        self.assertEqual(restarted.status()['config']['query'], 'Backend Python')
        self.assertEqual(restarted.status()['config']['companies'], ['amazon'])
        self.assertNotIn(TOKEN, json.dumps(restarted.status()))

    def test_pause_allows_test_but_not_digest_delivery(self):
        self.enable()
        self.telegram.failure = TelegramError('Retry', retryable=True)
        self.finish([self.job()])
        self.manager.save({'enabled': False})
        self.telegram.failure = None
        self.now += timedelta(minutes=5)
        self.manager.tick()
        self.assertFalse(self.telegram.sent)
        self.manager.test_message()
        self.manager.tick()
        self.assertEqual(len(self.telegram.sent), 1)
        self.assertIn('connected', self.telegram.sent[0][1])
        self.manager.save({'enabled': True})
        self.manager.tick()
        self.assertEqual(len(self.telegram.sent), 2)

    def test_partial_check_reports_failure_and_preserves_eligible_jobs(self):
        self.enable()
        self.finish([self.job()], status='partial', errors=[{'message': 'Amazon cooling down'}])
        state = self.manager.status()
        self.assertEqual(state['last_check_status'], 'partial')
        self.assertIsNone(state['last_success_at'])
        self.assertIn('cooling down', state['last_error'])
        self.assertEqual(len(self.telegram.sent), 1)

    def test_notification_type_switches(self):
        self.enable(notify_new=False)
        self.finish([self.job()])
        self.assertFalse(self.telegram.sent)
        self.finish([self.job(employer_updated_on='2026-09-22')])
        self.assertEqual(len(self.telegram.sent), 1)
        self.manager.save({'notify_new': True, 'notify_updates': False})
        self.finish([self.job('2'), self.job(employer_updated_at='2026-09-22T06:00:00Z')])
        self.assertEqual(len(self.telegram.sent), 2)
        self.assertNotIn('EMPLOYER UPDATE', self.telegram.sent[-1][1])

    def test_digest_chunks_are_bounded_and_sent_chunks_not_replayed(self):
        self.enable(max_jobs=100)
        self.finish([replace(self.job(str(i)), title='Engineer ' + '\U0001f600' * 80) for i in range(40)])
        while self.manager.status()['pending_deliveries']:
            self.now += timedelta(seconds=5)
            self.manager.tick()
        self.assertGreater(len(self.telegram.sent), 1)
        self.assertTrue(all(len(text.encode('utf-16-le')) // 2 <= 4096 for _, text in self.telegram.sent))
        all_messages = '\n'.join(text for _, text in self.telegram.sent)
        self.assertEqual(all_messages.count('NEW ·'), 40)


    def test_digest_is_repacked_if_saved_details_grow_before_retry(self):
        self.enable()
        self.telegram.failure = TelegramError('Retry', retryable=True)
        jobs = [self.job(str(index)) for index in range(8)]
        self.finish(jobs)
        for job in jobs:
            self.save_job(replace(job, title='Engineer ' + '\U0001f600' * 170,
                                  job_url='https://example.com/' + 'x' * 1450))
        self.telegram.failure = None
        self.now += timedelta(minutes=2)
        for _ in range(12):
            self.manager.tick()
            self.now += timedelta(seconds=5)
        self.assertEqual(sum(message.count('NEW ·') for _, message in self.telegram.sent), 8)
        self.assertTrue(all(len(message.encode('utf-16-le')) // 2 <= 4096 for _, message in self.telegram.sent))

    def test_same_source_id_at_different_companies_delivers_both(self):
        self.enable(companies=['microsoft', 'amazon'])
        self.finish([self.job(), replace(self.job(), company='amazon')])
        self.assertEqual(self.telegram.sent[0][1].count('NEW ·'), 2)

    def test_criteria_change_while_check_runs_does_not_send_previous_search(self):
        self.enable()
        self.manager.tick()
        self.manager.save({'query': 'Different keywords'})
        self.finish([self.job()])
        self.assertFalse(self.telegram.sent)



class TelegramTests(unittest.TestCase):
    def response(self, status, payload):
        response = Mock(status_code=status)
        response.json.return_value = payload
        return response

    def test_success_has_timeout_no_redirect_and_plain_text(self):
        session = Mock()
        session.post.return_value = self.response(200, {'ok': True, 'result': {'message_id': 7}})
        self.assertEqual(TelegramClient(session).send(TOKEN, '123', 'Hello <text>'), 7)
        kwargs = session.post.call_args.kwargs
        self.assertEqual(kwargs['timeout'], (10, 20))
        self.assertFalse(kwargs['allow_redirects'])
        self.assertNotIn('parse_mode', kwargs['json'])

    def test_429_honors_retry_after(self):
        session = Mock()
        session.post.return_value = self.response(429, {'ok': False, 'error_code': 429, 'parameters': {'retry_after': 333}})
        with self.assertRaises(TelegramError) as caught:
            TelegramClient(session).send(TOKEN, '123', 'Hi')
        self.assertEqual(caught.exception.retry_after, 333)

    def test_errors_never_echo_token_or_raw_response(self):
        for failure in [requests.ReadTimeout('secret ' + TOKEN), requests.ConnectionError(TOKEN)]:
            session = Mock()
            session.post.side_effect = failure
            with self.assertRaises(TelegramError) as caught:
                TelegramClient(session).send(TOKEN, '123', 'Hi')
            self.assertNotIn(TOKEN, str(caught.exception))
            self.assertTrue(caught.exception.uncertain)
        session = Mock()
        session.post.return_value = self.response(401, {'ok': False, 'description': TOKEN})
        with self.assertRaises(TelegramError) as caught:
            TelegramClient(session).send(TOKEN, '123', 'Hi')
        self.assertNotIn(TOKEN, str(caught.exception))
        self.assertFalse(caught.exception.retryable)

    def test_find_chats_returns_private_identifiers_not_message_content(self):
        session = Mock()
        session.post.return_value = self.response(200, {'ok': True, 'result': [
            {'message': {'text': 'private text', 'chat': {'id': 12, 'type': 'private', 'first_name': 'Test'}}},
            {'message': {'chat': {'id': -50, 'type': 'group', 'title': 'group'}}}]})
        self.assertEqual(TelegramClient(session).chats(TOKEN), [{'id': '12', 'label': 'Test'}])
        self.assertNotIn('offset', session.post.call_args.kwargs['json'])

    def test_local_token_roundtrip_and_environment_override(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {}, clear=True):
            store = TokenStore(Path(directory) / 'jobs.sqlite3')
            store.save(TOKEN)
            self.assertEqual(store.get(), TOKEN)
            if os.name == 'nt':
                self.assertNotIn(TOKEN.encode(), store.path.read_bytes())
            os.environ['JOBCRAWLER_TELEGRAM_TOKEN'] = '98765:' + 'b' * 35
            self.assertEqual(store.source, 'environment')
            self.assertEqual(store.get(), os.environ['JOBCRAWLER_TELEGRAM_TOKEN'])
            with self.assertRaises(ValueError):
                store.save(TOKEN)


class AlertWebTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.app = create_app(Path(directory.name) / 'jobs.sqlite3', providers={'microsoft': object},
                              telegram=FakeTelegram(), tokens=MemoryTokens())
        self.addCleanup(self.app.extensions['check_runner'].close)
        self.addCleanup(self.app.extensions['alert_manager'].close)
        self.client = self.app.test_client()
        self.headers = {'X-Local-Token': self.app.config['LOCAL_TOKEN']}

    def test_configuration_is_protected_validated_persisted_and_redacted(self):
        self.assertEqual(self.client.post('/api/alerts', json={}).status_code, 403)
        for value in [{'companies': []}, {'companies': ['bogus']}, {'max_jobs': True},
                      {'max_jobs': 201}, {'query': 'x' * 201}, {'enabled': 'true'}, {'chat_id': '@someone'},
                      {'enabled': True}, {'notify_updates': 1}, None]:
            with self.subTest(value=value):
                response = self.client.post('/api/alerts', json=value, headers=self.headers)
                self.assertIn(response.status_code, (400, 415))
        response = self.client.post('/api/alerts', json={'bot_token': TOKEN, 'chat_id': '123', 'query': 'Python'}, headers=self.headers)
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(TOKEN, response.get_data(as_text=True))
        self.assertEqual(self.client.get('/api/alerts').get_json()['config']['query'], 'Python')
        self.assertEqual(self.client.get('/alerts').status_code, 200)
        self.assertEqual(self.client.post('/api/alerts/test', json={}, headers=self.headers).status_code, 200)
        self.app.extensions['alert_manager'].tick()
        self.assertEqual(self.client.get('/api/alerts').get_json()['history'][0]['status'], 'sent')
        response = self.client.post('/api/alerts/telegram/chats', json={}, headers=self.headers)
        self.assertEqual(response.get_json()['chats'][0]['id'], '123')
