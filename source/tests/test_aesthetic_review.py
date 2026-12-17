import copy
from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from PIL import Image

from acceptance import make_review_record
from aesthetic_direction import save_direction
from aesthetic_review import commit, current_review, prepare, snapshot
from delivery_validation import review_inputs, selected_version
from execution_backend import HostJobBroker, context, host_robot
from production_budget import ProjectBudget
from production_engine import ProjectRunner, import_result
from production_store import ProductionStore
from robot import Provider, Robot


def png(color='red', compression=6):
    result = io.BytesIO()
    Image.new('RGBA', (256, 256), color).save(result, format='PNG', compress_level=compression)
    return result.getvalue()


def assessment(criteria, status='satisfied'):
    return {'summary': '独立审美建议', 'criteria': [dict(row, status=status,
        evidence='右上高光过密，轮廓完整；仅减少右上装饰，不改变主体身份。') for row in criteria],
        'issues': ['右上装饰过密'] if status == 'not_satisfied' else [],
        'suggested_correction': '只减少右上装饰，不修改其他区域。' if status == 'not_satisfied' else ''}


def response_for(payload, status='satisfied'):
    content = payload['input'][0]['content'][0]['text']
    criteria = json.loads(content.split('Caller-owned acceptance checklist (IDs must be returned exactly):\n')[1])
    return {'output': [{'content': [{'type': 'output_text', 'text': json.dumps(assessment(criteria, status), ensure_ascii=False)}]}],
        'usage': {'input_tokens': 20, 'output_tokens': 40}}


class AestheticReviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = ProductionStore(self.root)
        self.pid = self.store.create('一件红色完整图标')['id']
        self.store.change(self.pid, lambda doc: doc['settings'].update(mode='live', review=False,
            delivery='images', search_enabled=False, auto_tools=False))
        asset = self.store.add_asset(self.pid, {'name': '图标', 'kind': 'icon', 'prompt': '红色完整道具',
            'size': '256x256', 'transparent': False, 'requirements': ['保留完整轮廓']})['assets'][0]
        self.aid = asset['id']
        self.add_version('red')
        save_direction(self.store, self.pid, 'game_asset', brief={'palette': '红色主色'})

    def asset(self):
        return self.store.asset(self.store.get(self.pid), self.aid)

    def add_version(self, color):
        source = self.root / ('source-' + color + '.png')
        source.write_bytes(png(color))
        return import_result(self.store, self.pid, self.aid, source)

    def prepared(self):
        return prepare(self.store, self.pid, self.aid)

    def record(self, status='satisfied'):
        job = self.prepared()['job']
        return commit(self.store, self.pid, job['job_id'], assessment(job['criteria'], status))

    def test_prepare_persists_exact_candidate_and_reference_snapshots(self):
        doc = self.store.add_images(self.pid, [Image.new('RGB', (37, 41), 'blue')])
        ref = doc['attachments'][0]
        self.store.change(self.pid, lambda p: self.store.asset(p, self.aid).update(reference_ids=[ref['id']]))
        prepared = self.prepared()
        job = prepared['job']
        self.assertEqual(self.store.file(self.pid, job['candidate_file']).read_bytes(), prepared['candidate'])
        self.assertEqual(job['candidate_sha256'], hashlib.sha256(prepared['candidate']).hexdigest())
        self.assertEqual(len(job['reference_files']), 1)
        self.assertEqual(self.store.file(self.pid, job['reference_files'][0]['file']).read_bytes(), prepared['references'][0])
        self.assertEqual(job['reference_files'][0]['sha256'], hashlib.sha256(prepared['references'][0]).hexdigest())
        self.assertNotEqual(job['candidate_file'], selected_version(self.asset())['file'])
        self.assertTrue(all(row['criterion_id'].startswith('a_') for row in job['criteria']))

    def test_completed_review_is_cached_without_creating_another_job(self):
        first = self.record()
        cached = self.prepared()
        self.assertEqual(cached['cached']['job_id'], first['job_id'])
        self.assertEqual(len(self.store.get(self.pid)['aesthetic_review_jobs']), 1)
        self.assertFalse(first['stale'])
        self.assertEqual(first['status'], 'satisfied')
        self.assertEqual(commit(self.store, self.pid, first['job_id'], {'invalid': 'duplicate'}), first)

    def test_incomplete_and_uncertain_advice_are_visible_and_not_silently_retried(self):
        for value, expected in (({}, 'incomplete'), ('uncertain', 'uncertain')):
            with self.subTest(expected=expected):
                save_direction(self.store, self.pid, 'game_asset', expected)
                job = self.prepared()['job']
                raw = assessment(job['criteria'], value) if isinstance(value, str) else value
                record = commit(self.store, self.pid, job['job_id'], raw)
                self.assertEqual(record['status'], expected)
                self.assertEqual(self.prepared()['cached']['job_id'], job['job_id'])

    def test_changed_direction_invalidates_review_without_deleting_old_versions(self):
        first = self.record()
        before = copy.deepcopy(self.asset()['versions'])
        save_direction(self.store, self.pid, 'game_asset', '改成克制高光')
        doc = self.store.get(self.pid)
        self.assertIsNone(current_review(self.store, doc, self.store.asset(doc, self.aid)))
        self.assertEqual(self.asset()['versions'], before)
        self.assertEqual(doc['aesthetic_reviews'][0]['job_id'], first['job_id'])

    def test_single_asset_semantic_edits_invalidate_aesthetic_cache(self):
        self.record()
        asset = self.asset()
        before_input_revision = self.store.get(self.pid)['input_revision']
        self.store.edit_asset(self.pid, self.aid, dict(asset, prompt='蓝色细长道具',
            requirements=['完整轮廓', '左上打光'], delivery_size='128x128'), asset['revision'])
        doc = self.store.get(self.pid)
        self.assertEqual(doc['input_revision'], before_input_revision)
        self.assertIsNone(current_review(self.store, doc, self.store.asset(doc, self.aid)))
        self.assertIn('job', self.prepared())

    def test_administrative_lock_does_not_trigger_paid_recritique(self):
        first = self.record()
        self.store.lock_asset(self.pid, self.aid, True)
        self.assertEqual(self.prepared()['cached']['job_id'], first['job_id'])
        self.store.lock_asset(self.pid, self.aid, False)
        self.assertEqual(self.prepared()['cached']['job_id'], first['job_id'])

    def test_changed_selected_candidate_makes_late_response_historical(self):
        job = self.prepared()['job']
        old = selected_version(self.asset())
        self.add_version('blue')
        record = commit(self.store, self.pid, job['job_id'], assessment(job['criteria']))
        self.assertTrue(record['stale'])
        self.assertEqual(record['version_id'], old['id'])
        doc = self.store.get(self.pid)
        self.assertIsNone(current_review(self.store, doc, self.store.asset(doc, self.aid)))
        self.assertEqual(len(self.asset()['versions']), 2)
        self.assertEqual(self.store.file(self.pid, job['candidate_file']).read_bytes(), png('red'))

    def test_changed_reference_makes_late_response_historical(self):
        doc = self.store.add_images(self.pid, [Image.new('RGB', (32, 32), 'green')])
        ref = doc['attachments'][0]
        self.store.change(self.pid, lambda p: self.store.asset(p, self.aid).update(reference_ids=[ref['id']]))
        prepared = self.prepared()
        self.store.file(self.pid, ref['file']).write_bytes(png('blue'))
        record = commit(self.store, self.pid, prepared['job']['job_id'], assessment(prepared['job']['criteria']))
        self.assertTrue(record['stale'])
        self.assertEqual(record['reference_hashes'], [hashlib.sha256(prepared['references'][0]).hexdigest()])

    def test_tampered_candidate_is_rejected_before_prepare_and_current_cache(self):
        self.record()
        version = selected_version(self.asset())
        self.store.file(self.pid, version['file']).write_bytes(png('green'))
        doc = self.store.get(self.pid)
        self.assertIsNone(current_review(self.store, doc, self.store.asset(doc, self.aid)))
        with self.assertRaisesRegex(ValueError, '外部修改'):
            self.prepared()

    def test_tampered_snapshot_is_retained_stale_never_current(self):
        job = self.prepared()['job']
        self.store.file(self.pid, job['candidate_file']).write_bytes(png('green'))
        record = commit(self.store, self.pid, job['job_id'], assessment(job['criteria']))
        self.assertTrue(record['stale'])
        self.assertIsNone(current_review(self.store, self.store.get(self.pid), self.asset()))

    def test_returned_advice_survives_missing_candidate_snapshot_as_incomplete_history(self):
        job = self.prepared()['job']
        self.store.file(self.pid, job['candidate_file']).unlink()
        raw = assessment(job['criteria'])
        raw['summary'] = '已返回的候选审美意见不可因本地快照丢失而丢弃'
        record = commit(self.store, self.pid, job['job_id'], raw)
        self.assertTrue(record['stale'])
        self.assertEqual(record['status'], 'incomplete')
        self.assertIn(raw['summary'], json.dumps(self.store.get(self.pid), ensure_ascii=False))
        self.assertIsNone(current_review(self.store, self.store.get(self.pid), self.asset()))
        self.assertEqual(commit(self.store, self.pid, job['job_id'], {'invalid': 'duplicate'}), record)

    def test_returned_advice_survives_missing_reference_snapshot_as_incomplete_history(self):
        doc = self.store.add_images(self.pid, [Image.new('RGB', (32, 32), 'green')])
        self.store.change(self.pid, lambda p: self.store.asset(p, self.aid).update(reference_ids=[doc['attachments'][0]['id']]))
        job = self.prepared()['job']
        self.store.file(self.pid, job['reference_files'][0]['file']).unlink()
        raw = assessment(job['criteria'])
        raw['summary'] = '已返回的参考图审美意见不可因本地快照丢失而丢弃'
        record = commit(self.store, self.pid, job['job_id'], raw)
        self.assertTrue(record['stale'])
        self.assertEqual(record['status'], 'incomplete')
        self.assertIn(raw['summary'], json.dumps(self.store.get(self.pid), ensure_ascii=False))
        self.assertIsNone(current_review(self.store, self.store.get(self.pid), self.asset()))

    def test_negative_aesthetic_advice_never_changes_hard_reviews_or_human_acceptance(self):
        doc = self.store.get(self.pid)
        asset = self.asset()
        _, criteria, refs, ctx = review_inputs(self.store, doc, asset)
        version = selected_version(asset)
        hard = make_review_record(assessment(criteria), self.store.file(self.pid, version['file']).read_bytes(),
            refs, criteria=criteria, context=ctx)
        self.store.change(self.pid, lambda p: selected_version(self.store.asset(p, self.aid)).update(visual_reviews=[hard]))
        self.store.lock_asset(self.pid, self.aid, True)
        before = self.asset()
        record = self.record('not_satisfied')
        after = self.asset()
        self.assertEqual(record['status'], 'not_satisfied')
        self.assertTrue(after['locked'])
        self.assertEqual(after['state'], 'approved')
        self.assertEqual(after['human_approval'], before['human_approval'])
        self.assertEqual(after['versions'], before['versions'])
        _, hard_criteria, _, _ = review_inputs(self.store, self.store.get(self.pid), after)
        self.assertEqual(hard_criteria, criteria)
        self.assertFalse(any(row['criterion_id'].startswith('a_') for row in hard_criteria))

    def test_current_record_is_a_defensive_copy(self):
        self.record()
        current = current_review(self.store, self.store.get(self.pid), self.asset())
        current['snapshot']['asset_id'] = 'changed'
        again = current_review(self.store, self.store.get(self.pid), self.asset())
        self.assertEqual(again['snapshot']['asset_id'], self.aid)

    def test_no_real_candidate_and_demo_cannot_be_critiqued(self):
        self.store.change(self.pid, lambda doc: selected_version(self.store.asset(doc, self.aid)).update(demo=True))
        with self.assertRaisesRegex(ValueError, '真实的候选'):
            self.prepared()
        self.store.change(self.pid, lambda doc: self.store.asset(doc, self.aid).update(current_version=None))
        with self.assertRaises(ValueError):
            self.prepared()

    def api_config(self):
        return {'live_available': True, 'models': {'text': 'test-text', 'vision': 'test-vision', 'image': 'test-image'},
            'base_url': 'https://example.invalid/v1', 'provider_host': 'example.invalid', 'execution_backend': 'configured_api',
            'text_mode': 'responses', 'image_text_mode': 'responses', 'review_available': True, 'reasoning_effort': 'off',
            'image_reserve': 0, 'text_reserve': 0, 'assistant_api': {'enabled': False}}

    def test_configured_api_uses_shared_critique_contract_and_repeated_click_does_not_bill(self):
        config = self.api_config()
        provider = Provider(config, credential='synthetic-test-only', assistant_credential='')
        robot = Robot(self.root, provider=provider, config=config, recover=False)
        runner = ProjectRunner(self.store, robot)
        calls = []
        def call(_provider, path, payload):
            calls.append((path, copy.deepcopy(payload)))
            return response_for(payload, 'not_satisfied')
        before = copy.deepcopy(self.asset())
        with patch.object(Provider, 'call', call), patch('provider_extras.build_opener', side_effect=AssertionError('network forbidden')):
            first = runner.review_aesthetics(self.pid, self.aid)
            second = runner.review_aesthetics(self.pid, self.aid)
        self.assertEqual(len(calls), 1)
        self.assertEqual(first['job_id'], second['job_id'])
        self.assertEqual(first['status'], 'not_satisfied')
        self.assertEqual(ProjectBudget(self.store, self.pid).snapshot()['calls'], 1)
        self.assertEqual(self.asset(), before)
        self.assertEqual(self.store.get(self.pid)['runs'][-1]['billing']['billing_route'], 'api')

    def test_real_host_broker_uses_same_review_contract_without_api_or_image_generation(self):
        broker = HostJobBroker(self.root)
        self.addCleanup(broker.close)
        execution = context('host_session', session_id='aesthetic-session', capabilities=['text', 'vision'], max_calls=2, max_images=1)
        with patch('os.getenv', side_effect=AssertionError('API environment forbidden')), patch('robot.Provider.__init__', side_effect=AssertionError('API provider forbidden')):
            robot = host_robot(self.root, broker, execution, 'aesthetic-run', self.pid)
        runner = ProjectRunner(self.store, robot)
        before = copy.deepcopy(self.asset())
        with ThreadPoolExecutor(max_workers=1) as pool, patch('provider_extras.build_opener', side_effect=AssertionError('HTTP forbidden')):
            pending = pool.submit(runner.review_aesthetics, self.pid, self.aid)
            deadline = time.monotonic() + 5
            claimed = {'waiting': True}
            while time.monotonic() < deadline:
                claimed = broker.claim('aesthetic-run', 'aesthetic-session')
                if not claimed.get('waiting'):
                    break
                if pending.done():
                    pending.result()
                time.sleep(.01)
            if claimed.get('waiting'):
                broker.close()
                self.fail('Shared critique did not create a host job')
            self.assertEqual(claimed['kind'], 'review')
            binding = claimed['payload']['binding']
            self.assertEqual(binding['stage'], 'aesthetic_review')
            self.assertEqual(binding['asset_id'], self.aid)
            self.assertTrue(binding['aesthetic_job_id'])
            request = claimed['payload']['request']
            raw = response_for(request)['output'][0]['content'][0]['text']
            broker.mark_dispatched(claimed['id'], 'aesthetic-session', claimed['lease'])
            broker.complete(claimed['id'], 'aesthetic-session', claimed['lease'], {'text': raw, 'usage': {}})
            first = pending.result(timeout=5)
        self.assertEqual(first['status'], 'satisfied')
        self.assertEqual(runner.review_aesthetics(self.pid, self.aid)['job_id'], first['job_id'])
        self.assertEqual(len(broker.list('aesthetic-run')), 1)
        self.assertEqual(ProjectBudget(self.store, self.pid).snapshot()['calls'], 1)
        self.assertEqual(self.asset(), before)
        self.assertEqual(self.store.get(self.pid)['runs'][-1]['billing']['billing_route'], 'host_session')

    def test_host_planning_receives_structured_art_direction_without_polluting_hard_criteria(self):
        pid = self.store.create('制作一件完整红色图标')['id']
        self.store.change(pid, lambda doc: doc['settings'].update(mode='live', delivery='images',
            search_enabled=False, make_design=False, auto_tools=False))
        save_direction(self.store, pid, 'game_asset', '少量金色强调',
            {'purpose': '物品栏小图', 'palette': '红色主体、金色强调', 'lighting': '左上光'})
        broker = HostJobBroker(self.root)
        self.addCleanup(broker.close)
        execution = context('host_session', session_id='planning-session', capabilities=['text', 'vision'], max_calls=1)
        robot = host_robot(self.root, broker, execution, 'planning-run', pid)
        runner = ProjectRunner(self.store, robot)
        plan = {'style': '红色主色、克制金色强调', 'assumptions': [], 'research_gaps': [],
            'assets': [{'name': '红色图标', 'prompt': '完整红色道具', 'kind': 'icon',
                'size': '256x256', 'transparent': True, 'requirements': ['完整轮廓']}]}
        with ThreadPoolExecutor(max_workers=1) as pool, patch('provider_extras.build_opener', side_effect=AssertionError('HTTP forbidden')):
            pending = pool.submit(runner.plan, pid)
            claimed = {'waiting': True}
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                claimed = broker.claim('planning-run', 'planning-session')
                if not claimed.get('waiting'):
                    break
                if pending.done():
                    pending.result()
                time.sleep(.01)
            if claimed.get('waiting'):
                broker.close()
                self.fail('Planning did not create a host job')
            self.assertEqual(claimed['kind'], 'plan')
            text = claimed['payload']['request']['input'][0]['content'][0]['text']
            self.assertIn('用途：物品栏小图', text)
            self.assertIn('色彩角色：红色主体、金色强调', text)
            self.assertIn('光照方向：左上光', text)
            self.assertIn('不能覆盖用户硬要求', text)
            broker.mark_dispatched(claimed['id'], 'planning-session', claimed['lease'])
            broker.complete(claimed['id'], 'planning-session', claimed['lease'], {'text': json.dumps(plan, ensure_ascii=False), 'usage': {}})
            result = pending.result(timeout=5)
        self.assertEqual(result['phase'], 'planned')
        self.assertEqual(result['assets'][0]['requirements'], ['完整轮廓'])
        self.assertEqual(result['aesthetic_direction']['brief']['purpose'], '物品栏小图')
        self.assertEqual([job['kind'] for job in broker.list('planning-run')], ['plan'])


if __name__ == '__main__':
    unittest.main()
