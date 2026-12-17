"""Offline end-to-end project execution and concurrent human-edit protections."""
import base64
import copy
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw
from production_store import ProductionStore, asset_spec
from production_engine import ProjectRunner, parse_plan, selected_version, import_result, export_pack, remember_approved, import_design
from production_recovery import reconcile_project
from robot import Robot
from errors import ProviderError


def png():
    image = Image.new('RGBA', (256, 256))
    ImageDraw.Draw(image).rounded_rectangle((50, 40, 210, 210), radius=15, fill='white')
    stream = io.BytesIO()
    image.save(stream, format='PNG')
    return stream.getvalue()


class FakeProvider:
    def __init__(self):
        self.images = 0
        self.plans = 0
        self.searches = 0
        self.on_image = None
        self.config = {}

    def image(self, prompt, size, **kwargs):
        self.images += 1
        if self.on_image:
            self.on_image()
        return png(), {}

    def expand(self, prompt, search_query=None):
        self.searches += 1
        return '公开事实', [{'url': 'https://example.com/guide', 'title': '公开来源'}], {}

    def call(self, path, payload):
        if payload['instructions'].startswith('You are an advisory'):
            result = {'summary': '供人工核对', 'criteria': [{'requirement': '图标完整', 'status': 'satisfied', 'evidence': '轮廓完整'}], 'issues': [], 'suggested_correction': ''}
            # The real review contract now owns stable checklist IDs. Keep the
            # fixture a valid successful provider rather than weakening asserts.
            marker = 'Caller-owned acceptance checklist (IDs must be returned exactly):\n'
            content = payload['input'][0]['content'][0]['text']
            if marker in content:
                expected = json.loads(content.split(marker, 1)[1])
                result['criteria'] = [dict(row, status='satisfied', evidence='轮廓完整，符合给定要求。') for row in expected]
        else:
            self.plans += 1
            result = {'style': '克制的二维游戏图标风格', 'assumptions': [], 'research_gaps': [],
                      'assets': [{'name': name, 'kind': 'icon', 'prompt': name + '，完整独立图标', 'size': '256x256', 'transparent': True}
                                 for name in ('强化石', '金币') ]}
        return {'output': [{'content': [{'type': 'output_text', 'text': json.dumps(result, ensure_ascii=False)}]}], 'usage': {}}


class ProjectTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = ProductionStore(self.root)
        self.project = self.store.create('制作强化系统的两件图标', '强化系统')
        self.pid = self.project['id']
        self.provider = FakeProvider()
        self.robot = Robot(self.root / 'tasks', self.provider)
        self.robot.config.update(live_available=True, relay=False, review_available=True, text_mode='responses')
        self.provider.config = self.robot.config
        self.runner = ProjectRunner(self.store, self.robot)

    def settings(self, **values):
        p = self.store.get(self.pid)
        return self.store.update_input(self.pid, requirement=p['requirement'], title=p['title'], style=p['style'], settings=dict(p['settings'], **values))

    def add(self, name='强化石', **values):
        p = self.store.add_asset(self.pid, dict(name=name, prompt='完整强化石图标', size='256x256', kind='icon', **values))
        return p['assets'][-1]

    def test_images_persist_pixels_roles_dedupe_and_reopen(self):
        picture = Image.open(io.BytesIO(png()))
        p = self.store.add_images(self.pid, [picture, picture.copy()], 'style')
        self.assertEqual(len(p['attachments']), 1)
        attachment = p['attachments'][0]
        self.assertEqual(attachment['role'], 'style')
        with Image.open(self.store.file(self.pid, attachment['file'])) as actual:
            self.assertEqual(actual.tobytes(), picture.tobytes())
        reopened = ProductionStore(self.root).get(self.pid)
        self.assertEqual(reopened['attachments'], p['attachments'])

    def test_paths_cannot_escape_project(self):
        for name in ('../outside.png', '/absolute.png', 'C:/outside.png', 'x\\outside.png'):
            with self.assertRaises(ValueError):
                self.store.file(self.pid, name)

    def test_manual_change_during_generation_archives_old_result(self):
        self.settings(make_design=False, review=False)
        asset = self.add()
        def edit():
            self.store.edit_asset(self.pid, asset['id'], dict(asset, prompt='新需求：蓝色完整图标'), asset['revision'])
        self.provider.on_image = edit
        self.settings(mode='live')
        asset = self.store.get(self.pid)['assets'][0]
        self.provider.on_image = lambda: self.store.edit_asset(self.pid, asset['id'], dict(asset, prompt='新需求：蓝色完整图标'), asset['revision'])
        self.runner.run(self.pid)
        result = self.store.get(self.pid)['assets'][0]
        self.assertEqual(result['prompt'], '新需求：蓝色完整图标')
        self.assertIsNone(result['current_version'])
        self.assertTrue(result['versions'][0]['stale'])
        self.assertEqual(self.provider.images, 1)

    def test_lock_during_execution_prevents_publication(self):
        asset = self.add()
        path = self.root / 'human.png'
        path.write_bytes(png())
        import_result(self.store, self.pid, asset['id'], path)
        current = self.store.get(self.pid)['assets'][0]
        rid = self.store.start(self.pid, 'generating', asset['id'])
        self.store.lock_asset(self.pid, asset['id'], True)
        p = self.store.finish(self.pid, rid, version={'file': 'new.png', 'source': 'test'})
        self.assertEqual(p['assets'][0]['current_version'], current['current_version'])
        self.assertTrue(p['assets'][0]['locked'])
        self.assertTrue(p['assets'][0]['versions'][-1]['stale'])

    def test_pause_finishes_current_asset_and_resume_does_not_duplicate_it(self):
        self.settings(mode='live', make_design=False, review=False)
        self.add()
        self.add('金币')
        self.provider.on_image = lambda: self.store.pause(self.pid)
        self.runner.run(self.pid)
        self.assertEqual(self.provider.images, 1)
        self.assertEqual(self.store.get(self.pid)['assets'][0]['state'], 'review')
        self.provider.on_image = None
        self.store.pause(self.pid, False)
        self.runner.run(self.pid)
        self.assertEqual(self.provider.images, 2)
        self.assertTrue(all(row['current_version'] for row in self.store.get(self.pid)['assets']))

    def test_design_pause_is_not_regenerated_when_pause_setting_changes(self):
        self.settings(pause_after_design=True)
        self.add()
        self.runner.run(self.pid)
        p = self.store.get(self.pid)
        design = p['design_version']
        self.assertTrue(p['pause_requested'])
        self.settings(pause_after_design=False)
        self.assertEqual(self.store.get(self.pid)['design_version'], design)
        self.store.pause(self.pid, False)
        self.runner.run(self.pid)
        p = self.store.get(self.pid)
        self.assertEqual(len(p['design_versions']), 1)
        self.assertTrue(p['assets'][0]['current_version'])

    def test_live_plan_uses_vision_attachments_and_preserves_editable_input(self):
        self.settings(mode='live', make_design=False)
        p = self.store.add_images(self.pid, [Image.open(io.BytesIO(png()))], 'layout')
        original = self.provider.call
        def inspect(path, payload):
            self.assertTrue(any(row.get('type') == 'input_image' for row in payload['input'][0]['content']))
            return original(path, payload)
        self.provider.call = inspect
        self.runner.plan(self.pid)
        p = self.store.get(self.pid)
        self.assertEqual(len(p['assets']), 2)
        self.assertEqual(p['style'], '')
        self.assertIn('二维', p['inferred_style'])
        with self.assertRaisesRegex(ValueError, '已有素材清单'):
            self.runner.plan(self.pid)

    def test_research_stops_early_when_no_more_gaps(self):
        self.settings(mode='live', search_query='游戏强化图标的常见材质', research_rounds=5)
        self.runner.plan(self.pid)
        p = self.store.get(self.pid)
        self.assertEqual(self.provider.searches, 1)
        self.assertEqual(self.provider.plans, 1)
        self.assertEqual(p['research'][0]['sources'][0]['title'], '公开来源')

    def test_uncertain_request_blocks_replay(self):
        self.settings(mode='live', make_design=False, review=False)
        self.add()
        def fail():
            raise ProviderError('超时', outcome='unknown')
        self.provider.on_image = fail
        with self.assertRaises(ValueError):
            self.runner.run(self.pid)
        with self.assertRaises(ValueError):
            self.runner.run(self.pid)
        self.assertEqual(self.provider.images, 1)
        self.assertTrue(self.store.get(self.pid)['pause_requested'])

    def test_restart_never_calls_provider_and_requires_reconciliation(self):
        asset = self.add()
        self.store.start(self.pid, 'generating', asset['id'])
        reopened = ProductionStore(self.root)
        reopened.recover()
        p = reopened.get(self.pid)
        self.assertTrue(p['pause_requested'])
        self.assertEqual(p['runs'][-1]['status'], 'uncertain')
        report = reconcile_project(reopened, self.robot, self.pid)
        self.assertEqual(report['unresolved'], 1)
        report = reconcile_project(reopened, self.robot, self.pid, abandon_unknown=True)
        self.assertEqual(report['abandoned'], 1)
        self.assertEqual(self.provider.images, 0)

    def test_stale_snapshot_rejected_before_dispatch(self):
        asset = self.add()
        self.store.edit_asset(self.pid, asset['id'], dict(asset, prompt='改变内容'), asset['revision'])
        with self.assertRaisesRegex(ValueError, '素材刚刚更新'):
            self.store.start(self.pid, 'generating', asset['id'], asset_revision=asset['revision'])

    def test_unknown_reference_ids_and_duplicate_plan_names_rejected(self):
        data = {'style': '', 'assets': [{'name': '按钮', 'prompt': '按钮', 'reference_ids': ['f' * 32]}]}
        with self.assertRaises(ValueError):
            parse_plan(json.dumps(data), [])
        data['assets'][0]['reference_ids'] = []
        data['assets'] *= 2
        with self.assertRaisesRegex(ValueError, '重名'):
            parse_plan(json.dumps(data), [])

    def test_locked_asset_is_skipped_and_export_is_simple(self):
        self.settings(make_design=False)
        asset = self.add()
        image = self.root / 'edit.png'
        image.write_bytes(png())
        import_result(self.store, self.pid, asset['id'], image)
        with self.assertRaises(ValueError):
            export_pack(self.store, self.pid, self.root)
        self.store.lock_asset(self.pid, asset['id'], True)
        self.runner.run(self.pid)
        self.assertEqual(self.provider.images, 0)
        output = export_pack(self.store, self.pid, self.root)
        self.assertEqual(sorted(path.suffix for path in output.iterdir()), ['.jpg', '.json', '.png'])
        manifest = json.loads((output / '素材清单.json').read_text(encoding='utf-8'))
        self.assertEqual(manifest['assets'][0]['size'], [256, 256])

    def test_real_pipeline_checks_alpha_dimensions_without_resizing(self):
        self.settings(mode='live', make_design=False)
        self.add()
        self.runner.run(self.pid)
        asset = self.store.get(self.pid)['assets'][0]
        result = selected_version(asset)
        self.assertTrue(result['processed'])
        self.assertEqual(result['pixel_size'], [256, 256])
        self.assertEqual(result['issues'], [])
        self.assertEqual(self.provider.images, 1)

    def test_multiple_initial_references_reach_edit_and_review(self):
        self.settings(mode='live', make_design=False)
        p = self.store.add_images(self.pid, [Image.new('RGB', (8, 8), 'red'), Image.new('RGB', (8, 8), 'blue')])
        self.add(reference_ids=[row['id'] for row in p['attachments']])
        original = self.provider.call
        def review(path, payload):
            count = sum(row.get('type') == 'input_image' for row in payload['input'][0]['content'])
            self.assertEqual(count, 3)  # candidate plus two real references
            return original(path, payload)
        self.provider.call = review
        with patch('provider_extras.edit_image', return_value=(png(), {})) as edit:
            self.runner.run(self.pid)
        self.assertEqual(len(edit.call_args.kwargs['reference_images']), 1)
        self.assertEqual(self.provider.images, 0)

    def test_human_edit_is_used_as_base_for_next_round(self):
        self.settings(mode='live', make_design=False, review=False)
        asset = self.add()
        image = self.root / 'human.png'
        image.write_bytes(png())
        import_result(self.store, self.pid, asset['id'], image)
        asset = self.store.get(self.pid)['assets'][0]
        self.store.edit_asset(self.pid, asset['id'], dict(asset, prompt='把白色改为蓝色，其余保留'), asset['revision'])
        with patch('provider_extras.edit_image', return_value=(png(), {})) as edit:
            self.runner.run(self.pid)
        self.assertEqual(edit.call_args.args[3], png())
        self.assertEqual(len(self.store.get(self.pid)['assets'][0]['versions']), 3)

    def test_selected_auto_size_does_not_crash_local_checks(self):
        self.settings(mode='live', make_design=False, review=False)
        asset = self.store.add_asset(self.pid, {'name': '自动尺寸图标', 'prompt': '图标', 'size': 'auto'})
        self.runner.run(self.pid)
        self.assertEqual(self.store.get(self.pid)['assets'][0]['state'], 'review')

    def test_learning_only_after_human_approval_and_in_existing_memory_ui_store(self):
        from app_memory import AppMemory
        asset=self.add()
        source=self.root/'approved.png';source.write_bytes(png())
        import_result(self.store,self.pid,asset['id'],source)
        self.assertIsNone(remember_approved(self.store,self.root,self.pid,asset['id']))
        self.store.lock_asset(self.pid,asset['id'],True)
        remember_approved(self.store,self.root,self.pid,asset['id'])
        self.assertEqual(len(AppMemory(self.root).cases()),1)

    def test_project_planning_and_search_are_visible_in_existing_ledger(self):
        from ledger import LedgerStore
        self.settings(mode='live',search_query='公开的装备强化材料',research_rounds=2)
        self.runner.plan(self.pid)
        ledger=LedgerStore(self.root)
        rows,_=ledger.reconcile()
        self.assertEqual(len(rows),2)
        self.assertEqual({row['stage'] for row in rows},{'planning','research'})
        self.assertTrue(all(row['status']=='returned' for row in rows))
        ledger.set_actual(rows[0]['record_id'],'0.01')
        rows,_=ledger.reconcile()
        self.assertTrue(any(row['actual_usd']=='0.01' for row in rows))

    def test_export_rejects_external_mutation_of_an_approved_version(self):
        asset=self.add()
        source=self.root/'approved.png';source.write_bytes(png())
        import_result(self.store,self.pid,asset['id'],source)
        p=self.store.lock_asset(self.pid,asset['id'],True)
        version=selected_version(p['assets'][0])
        Image.new('RGBA',(256,256),'red').save(self.store.file(self.pid,version['file']))
        with self.assertRaisesRegex(ValueError,'外部修改'):
            export_pack(self.store,self.pid,self.root)
        self.assertFalse(any(path.name.startswith('素材包-') for path in self.root.iterdir()))

    def test_four_initial_references_are_not_silently_discarded(self):
        encoded=base64.b64encode(png()).decode()
        task=self.robot.plan({'prompt':'保留四张参考图要求','mode':'live','max_images':1,'max_revisions':0,
            'expand_prompt':False,'consent_external':True,'reference_consent':True,
            'reference':{'data_b64':encoded},'additional_references':[{'data_b64':encoded}]*3})
        self.assertEqual(len(task['initial_reference_files']),3)
        with patch('provider_extras.edit_image',return_value=(png(),{})) as edit:
            self.robot.generate(task['id'],True)
        self.assertEqual(len(edit.call_args.kwargs['reference_images']),3)

    def test_inferred_attachment_roles_are_validated_and_visible_in_plan(self):
        attachment={'id':'e'*32,'role':'reference'}
        value={'style':'','assets':[{'name':'图标','prompt':'完整图标'}],
               'attachment_roles':{attachment['id']:'identity'}}
        plan=parse_plan(json.dumps(value),[attachment])
        self.assertEqual(plan['attachment_roles'][attachment['id']],'identity')
        value['attachment_roles'][attachment['id']]=[]
        with self.assertRaises(ValueError):parse_plan(json.dumps(value),[attachment])

    def test_human_import_can_be_reviewed_without_another_image_generation(self):
        self.settings(mode='live',make_design=False,reworks=0)
        asset=self.add()
        source=self.root/'manual.png';source.write_bytes(png())
        import_result(self.store,self.pid,asset['id'],source)
        self.runner.run(self.pid)
        result=selected_version(self.store.get(self.pid)['assets'][0])
        self.assertTrue(result['processed'])
        self.assertTrue(result['visual_reviews'])
        self.assertEqual(self.provider.images,0)
        from ledger import LedgerStore
        rows,_=LedgerStore(self.root).reconcile()
        self.assertEqual(rows[0]['stage'],'reviewing')

    def test_manual_design_keeps_locked_assets_and_becomes_generation_reference(self):
        first=self.add();second=self.add('金币')
        source=self.root/'manual-design.png';source.write_bytes(png())
        import_result(self.store,self.pid,first['id'],source)
        self.store.lock_asset(self.pid,first['id'],True)
        before=self.store.get(self.pid)['input_revision']
        p=import_design(self.store,self.pid,source)
        self.assertEqual(p['input_revision'],before+1)
        self.assertTrue(p['assets'][0]['locked'])
        self.assertEqual(p['design_versions'][-1]['source'],'human')
        self.settings(mode='live',make_design=False,review=False)
        p=import_design(self.store,self.pid,source)
        paths=self.runner._reference_paths(p,p['assets'][1])
        self.assertEqual(paths[0],self.store.file(self.pid,p['design_versions'][-1]['file']))
        Image.new('RGBA',(256,256),'red').save(paths[0])
        with self.assertRaisesRegex(ValueError,'外部修改'):self.runner._reference_paths(p,p['assets'][1])
