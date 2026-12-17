"""Shared runner/layout integration using synthetic transport only."""
import base64
import copy
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from PIL import Image

from delivery_validation import selected_version, validate_delivery
from design_inputs import import_design_images, set_design_input
from execution_backend import HostJobBroker, context, host_robot
from layout_contracts import bind_asset, bind_canvas, get_preset, set_preset
from production_engine import ProjectRunner, export_pack, import_result
from production_store import ProductionStore
from robot import Provider, Robot


SLOT = 'zhujiemian_youshang/MonsterHP/progressBackground'


def png(size, color='red'):
    stream = io.BytesIO()
    Image.new('RGBA', size, color).save(stream, format='PNG')
    return stream.getvalue()


class OfflineApi(Provider):
    def __init__(self, config):
        super().__init__(config, credential='synthetic-test-only', assistant_credential='')
        self.outputs = []
        self.image_calls = []
        self.review_calls = []
    def _image(self, prompt, size, refs):
        self.image_calls.append({'prompt': prompt, 'size': size, 'refs': refs})
        if not self.outputs:
            raise AssertionError('Unexpected extra image call')
        return self.outputs.pop(0), {}
    def image(self, prompt, size, *, on_partial=None):
        return self._image(prompt, size, [])
    def execute_image_edit(self, prompt, size, image_bytes, reference_images=None, *, on_partial=None):
        return self._image(prompt, size, [image_bytes] + list(reference_images or []))
    def expand(self,prompt,search_query=None):
        assert search_query is None
        return '保留原槽位、画布与主体的绘图说明',[],{}
    def call(self, path, payload):
        self.review_calls.append(copy.deepcopy(payload))
        content = payload['input'][0]['content'][0]['text']
        criteria = json.loads(content.split('Caller-owned acceptance checklist (IDs must be returned exactly):\n', 1)[1])
        raw = {'summary': '离线契约夹具，不代表真实视觉质量', 'criteria': [dict(row, status='satisfied',
            evidence='合成图中可见完整单色主体及透明留边，验证调用绑定。') for row in criteria], 'issues': [], 'suggested_correction': ''}
        return {'output': [{'content': [{'type': 'output_text', 'text': json.dumps(raw, ensure_ascii=False)}]}], 'usage': {}}


class LayoutExecutionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = ProductionStore(self.root)
        self.pid = self.store.create('制作一件可原位替换的道具PNG')['id']
        self.store.change(self.pid, lambda doc: doc['settings'].update(mode='live', delivery='images',
            make_design=False, review=False, reworks=0, auto_tools=False,
            process_transparency=False, search_enabled=False))
        self.aid = self.store.add_asset(self.pid, {'name': '槽位素材', 'kind': 'illustration',
            'prompt': '完整红色道具', 'size': '256x256', 'transparent': False})['assets'][0]['id']
        broker = HostJobBroker(self.root)
        self.addCleanup(broker.close)
        config = host_robot(self.root, broker, context('host_session', session_id='config', capabilities=['text', 'vision', 'imagegen']), 'config', self.pid).config
        config = copy.deepcopy(config)
        config.update(execution_backend='configured_api', base_url='https://example.invalid/v1', provider_host='example.invalid')
        config.pop('execution_run_id', None)
        self.provider = OfflineApi(config)
        self.robot = Robot(self.root, provider=self.provider, config=config, recover=False)
        self.runner = ProjectRunner(self.store, self.robot)

    def bind(self, fit='none'):
        set_preset(self.store, self.pid, True)
        bind_asset(self.store, self.pid, self.aid, SLOT, fit)

    def asset(self):
        return self.store.asset(self.store.get(self.pid), self.aid)

    def test_explicit_contain_is_followed_by_processing_and_only_final_review(self):
        self.store.change(self.pid, lambda doc: (doc['settings'].update(review=True, process_transparency=True),
            self.store.asset(doc, self.aid).update(transparent=True)))
        self.bind('contain')
        self.provider.outputs = [png((256, 256))]
        self.runner.run(self.pid)
        project = self.store.get(self.pid)
        self.assertEqual(len(self.provider.image_calls), 1)
        self.assertEqual(len(self.provider.review_calls), 1)
        self.assertTrue(any(row['stage'] == 'processing' for row in project['runs']))
        versions = self.asset()['versions']
        self.assertTrue(any(row['source'] == 'layout_contain' for row in versions))
        current = selected_version(self.asset())
        self.assertTrue(current['processed'])
        reviewed = next(part for part in self.provider.review_calls[0]['input'][0]['content'] if part['type'] == 'input_image')
        actual_reviewed = base64.b64decode(reviewed['image_url'].split(',', 1)[1])
        self.assertEqual(hashlib.sha256(actual_reviewed).hexdigest(), current['sha256'])
        with Image.open(io.BytesIO(actual_reviewed)) as image:
            self.assertEqual(image.size, (176, 12))
            self.assertEqual(image.convert('RGBA').getchannel('A').getextrema()[0], 0)
        self.assertFalse(self.asset()['locked'])

    def test_known_wrong_native_raw_none_is_retained_without_review_or_ordinary_continue_redispatch(self):
        self.store.change(self.pid, lambda doc: doc['settings'].update(review=True))
        self.bind()
        raw = png((256, 256))
        self.provider.outputs = [raw]
        self.runner.run(self.pid)
        first = selected_version(self.asset())
        self.assertEqual(self.store.file(self.pid, first['file']).read_bytes(), raw)
        self.assertFalse(validate_delivery(self.store, self.store.get(self.pid))['ok'])
        self.runner.run(self.pid)
        self.assertEqual(len(self.provider.image_calls), 1)
        self.assertEqual(self.provider.review_calls, [])
        self.assertEqual(self.asset()['current_version'], first['id'])
        self.assertFalse(self.asset()['locked'])

    def test_new_design_default_and_explicit_saved_canvas_generate_different_exact_sizes(self):
        set_preset(self.store, self.pid, True)
        self.provider.outputs = [png((1280, 720)), png((1920, 1080), 'blue')]
        self.runner.exclusive(self.pid, lambda: self.runner._generate(self.pid))
        self.assertEqual(self.provider.image_calls[0]['size'], '1280x720')
        bind_canvas(self.store, self.pid, 'zhujiemian_youshang')
        self.runner.exclusive(self.pid, lambda: self.runner._generate(self.pid))
        self.assertEqual(self.provider.image_calls[1]['size'], 'auto')
        project = self.store.get(self.pid)
        version = next(row for row in project['design_versions'] if row['id'] == project['design_version'])
        with Image.open(self.store.file(self.pid, version['file'])) as image:
            self.assertEqual(image.size, (1920, 1080))
        self.assertIn('1920x1080', self.provider.image_calls[1]['prompt'])

    def test_existing_wrong_final_design_blocks_before_single_asset_image(self):
        path = self.root / 'wrong-final.png'
        path.write_bytes(png((320, 200)))
        candidate = import_design_images(self.store, self.pid, [path])['added'][0]
        self.bind()
        set_design_input(self.store, self.pid, candidate['id'], 'final')
        self.runner.run(self.pid)
        self.assertEqual(self.provider.image_calls, [])
        self.assertEqual(self.provider.review_calls, [])
        self.assertTrue(self.store.get(self.pid)['pause_requested'])

    def test_no_overall_design_is_optional_for_bound_single_asset(self):
        self.bind()
        self.provider.outputs = [png((176, 12))]
        self.runner.run(self.pid)
        self.assertEqual(len(self.provider.image_calls), 1)
        self.assertEqual(self.provider.review_calls, [])
        self.assertIsNone(self.store.get(self.pid)['design_version'])
        self.assertTrue(validate_delivery(self.store, self.store.get(self.pid))['ok'])

    def test_unbound_asset_pauses_before_model_and_never_claims_layout_success(self):
        set_preset(self.store, self.pid, True)
        self.runner.run(self.pid)
        self.assertEqual(self.provider.image_calls, [])
        self.assertEqual(self.provider.review_calls, [])
        self.assertTrue(self.store.get(self.pid)['pause_requested'])
        self.assertFalse(validate_delivery(self.store, self.store.get(self.pid))['ok'])

    def test_shared_resource_conflicts_block_whole_pack_and_are_manifested(self):
        self.bind()
        second = self.store.add_asset(self.pid, {'name': '共用资源的另一个槽位', 'prompt': '另一个颜色',
            'size': '256x256', 'transparent': False})['assets'][-1]['id']
        slot = next(row for row in get_preset()['slots'] if row['resource_id'] == self.asset()['layout_binding']['slot']['resource_id'] and row['slot_id'] != SLOT)
        bind_asset(self.store, self.pid, second, slot['slot_id'])
        for aid, color in ((self.aid, 'red'), (second, 'blue')):
            source = self.root / (aid + '.png')
            source.write_bytes(png((176, 12), color))
            import_result(self.store, self.pid, aid, source)
        report = validate_delivery(self.store, self.store.get(self.pid))
        self.assertFalse(report['ok'])
        self.assertTrue(any(row['check_id'] == 'layout_shared_resource' for row in report['issues']))
        self.store.change(self.pid, lambda doc: [row.update(locked=True) for row in doc['assets']])
        with self.assertRaises(ValueError):
            export_pack(self.store, self.pid, self.root / 'export')


if __name__ == '__main__':
    unittest.main()
