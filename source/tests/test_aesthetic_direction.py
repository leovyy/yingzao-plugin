import copy
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

from aesthetic_direction import (BRIEF_FIELDS, PROFILE_LABELS, digest, direction,
    guidance, normalize, rubric, save_direction)
from production_engine import import_result
from production_store import ProductionStore


def png(color):
    output = io.BytesIO()
    Image.new('RGBA', (256, 256), color).save(output, format='PNG')
    return output.getvalue()


class DirectionNormalizationTests(unittest.TestCase):
    def test_default_is_disabled_until_explicitly_saved(self):
        self.assertFalse(direction({})['enabled'])
        self.assertEqual(guidance({}), '')
        self.assertEqual(normalize(), {'schema': 1, 'profile': 'preserve', 'notes': '', 'brief': {}})

    def test_normalize_trims_and_preserves_structured_fields(self):
        value = normalize('game_ui', ' 保留紫色品牌 ',
            {'palette': ' 主紫色、金色强调 ', 'spacing': ' ', 'purpose': ' 密集桌面生产工具 '})
        self.assertEqual(value['notes'], '保留紫色品牌')
        self.assertEqual(value['brief'], {'palette': '主紫色、金色强调', 'purpose': '密集桌面生产工具'})
        self.assertEqual(normalize('game_asset', 'x' * 1600, {'materials': 'x' * 500})['notes'], 'x' * 1600)

    def test_invalid_profiles_notes_and_brief_are_rejected_before_persistence(self):
        for profile in ('unknown', None, 5, [], {}):
            with self.subTest(profile=profile), self.assertRaises(ValueError):
                normalize(profile)
        for notes in (None, 1, [], 'x' * 1601):
            with self.subTest(notes_type=type(notes).__name__), self.assertRaises(ValueError):
                normalize(notes=notes)
        for brief in ([], {'unexpected': 'x'}, {'purpose': None}, {'purpose': ['x']}, {'purpose': 'x' * 501}):
            with self.subTest(brief=brief), self.assertRaises(ValueError):
                normalize(brief=brief)

    def test_fingerprint_is_stable_for_key_order_but_changes_with_direction(self):
        first = normalize('game_ui', '清晰', {'palette': '紫色', 'purpose': '生产'})
        reordered = normalize('game_ui', '清晰', {'purpose': '生产', 'palette': '紫色'})
        self.assertEqual(digest(first), digest(reordered))
        self.assertNotEqual(digest(first), digest(normalize('game_ui', '更克制', first['brief'])))

    def test_profile_rubrics_are_fixed_explainable_and_advisory(self):
        by_profile = {}
        for profile in PROFILE_LABELS:
            project = {'aesthetic_direction': normalize(profile)}
            first = rubric(project)
            self.assertEqual(first, rubric(copy.deepcopy(project)))
            self.assertEqual(len(first), len({row['criterion_id'] for row in first}))
            self.assertTrue(all(row['criterion_id'].startswith('a_') and row['source'] == 'aesthetic_advisory' for row in first))
            self.assertTrue(all(row['requirement'].strip() for row in first))
            by_profile[profile] = '\n'.join(row['requirement'] for row in first)
        self.assertIn('信息层级', by_profile['game_ui'])
        self.assertIn('主体轮廓', by_profile['game_asset'])
        self.assertIn('前中后景', by_profile['illustration'])
        self.assertNotIn('主体轮廓', by_profile['game_ui'])

    def test_native_control_asset_receives_readability_guidance_without_rebranding(self):
        project = {'aesthetic_direction': normalize('preserve', brief={'palette': '保留紫色品牌'})}
        rules = '\n'.join(row['requirement'] for row in rubric(project, {'kind': 'panel'}))
        self.assertIn('信息层级', rules)
        self.assertIn('保留紫色品牌', guidance(project))
        self.assertIn('不机械禁用紫色', guidance(project))
        self.assertIn('不能覆盖用户硬要求', guidance(project))


class DirectionPersistenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = ProductionStore(self.root)
        self.pid = self.store.create('透明游戏图标')['id']
        self.store.change(self.pid, lambda doc: doc['settings'].update(review=False, delivery='images'))
        asset = self.store.add_asset(self.pid, {'name': '图标', 'prompt': '红色完整图标',
            'size': '256x256', 'transparent': False})['assets'][0]
        self.aid = asset['id']
        for index, color in enumerate(('red', 'blue')):
            source = self.root / ('source-' + str(index) + '.png')
            source.write_bytes(png(color))
            import_result(self.store, self.pid, self.aid, source)

    def test_notes_edit_keeps_host_structured_brief_without_model_calls(self):
        structured = {'purpose': '物品栏强化素材', 'palette': '紫色主体、少量金色', 'perspective': '等距'}
        before = copy.deepcopy(self.store.get(self.pid)['assets'][0]['versions'])
        with patch('provider_extras.review_image', side_effect=AssertionError('saving direction must not call models')):
            first = save_direction(self.store, self.pid, 'game_asset', '首版', structured)
            later = save_direction(self.store, self.pid, 'game_asset', ' 仅调整备注 ')
        self.assertEqual(later['brief'], structured)
        self.assertNotEqual(first['fingerprint'], later['fingerprint'])
        doc = self.store.get(self.pid)
        self.assertEqual(doc['assets'][0]['versions'], before)
        self.assertEqual(doc['runs'], [])
        self.assertEqual(doc['aesthetic_direction_history'][0]['value']['brief'], structured)

    def test_same_normalized_direction_is_revision_noop(self):
        save_direction(self.store, self.pid, 'game_asset', '首版', {'purpose': '道具'})
        before = self.store.get(self.pid)
        save_direction(self.store, self.pid, 'game_asset', ' 首版 ', {'purpose': ' 道具 '})
        after = self.store.get(self.pid)
        self.assertEqual(after['input_revision'], before['input_revision'])
        self.assertEqual(after['style_revision'], before['style_revision'])
        self.assertEqual(after['assets'][0]['revision'], before['assets'][0]['revision'])
        self.assertEqual(after.get('aesthetic_direction_history', []), [])

    def test_explicit_empty_brief_clears_it_and_keeps_prior_value_in_history(self):
        save_direction(self.store, self.pid, 'game_asset', brief={'lighting': '左上'})
        saved = save_direction(self.store, self.pid, 'game_asset', brief={})
        self.assertEqual(saved['brief'], {})
        self.assertEqual(self.store.get(self.pid)['aesthetic_direction_history'][0]['value']['brief'], {'lighting': '左上'})

    def test_direction_change_keeps_candidate_files_and_existing_human_decision(self):
        self.store.lock_asset(self.pid, self.aid, True)
        before = self.store.get(self.pid)['assets'][0]
        before_bytes = {row['id']: self.store.file(self.pid, row['file']).read_bytes() for row in before['versions']}
        save_direction(self.store, self.pid, 'game_ui', '只记录新方向，不能自动接受或抹去旧批准')
        after = self.store.get(self.pid)['assets'][0]
        self.assertTrue(after['locked'])
        self.assertEqual(after['human_approval'], before['human_approval'])
        self.assertEqual(after['versions'], before['versions'])
        self.assertEqual(after['current_version'], before['current_version'])
        self.assertEqual({row['id']: self.store.file(self.pid, row['file']).read_bytes() for row in after['versions']}, before_bytes)

    def test_direction_change_pauses_running_project_and_invalidates_unlocked_inputs(self):
        before = self.store.get(self.pid)
        self.store.start(self.pid, 'planning')
        save_direction(self.store, self.pid, 'game_asset', '新材质方向')
        after = self.store.get(self.pid)
        self.assertTrue(after['pause_requested'])
        self.assertGreater(after['input_revision'], before['input_revision'])
        self.assertGreater(after['assets'][0]['revision'], before['assets'][0]['revision'])
        self.assertEqual(after['assets'][0]['state'], 'review')
        self.assertEqual(after['assets'][0]['versions'], before['assets'][0]['versions'])

    def test_invalid_save_is_atomic(self):
        before = self.store.get(self.pid)
        with self.assertRaises(ValueError):
            save_direction(self.store, self.pid, 'game_asset', brief={'palette': 'x' * 501})
        self.assertEqual(self.store.get(self.pid), before)


if __name__ == '__main__':
    unittest.main()
