import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from PIL import Image

from creative_quality import step_contract
from game_feature_poster import profile, validate_evidence
from prompt_engine import host_prompt
from workflow_repository import skills_for


REQUEST = ('为魔之谷制作横版游戏广告。用原模型渲染，右手操作界面，'
           '实机界面别重画，原Logo大小位置固定，人物和背景不要分开渲染，整图精修。')


class FeaturePosterTest(unittest.TestCase):
    def test_scoped_routing_and_current_visual_gates(self):
        selected = profile('posters', REQUEST)
        self.assertEqual(selected['criteria'], ['feature_truth', 'model_identity', 'action_contact',
                         'locked_gameplay_ui', 'fixed_game_brand', 'whole_scene'])
        self.assertTrue(any(s['id']=='game-feature-poster' for s in skills_for(None, 'posters', REQUEST)))
        self.assertIsNone(profile('web_ui', REQUEST))
        self.assertIsNone(profile('posters', '做张节日广告，标题置顶'))
        self.assertIsNone(profile('posters', '为原创游戏做概念宣传'))
        row = step_contract({'input_revision':4,'workflow_context':{'quality_policy':1}},
                            {'quality_stage':'keyframe','feature_poster':selected}, ['image_generation'])
        self.assertTrue(row['hand_review'])
        self.assertEqual(row['criteria'][-6:], selected['criteria'])

    def test_prompt_prepares_actual_reference_and_protection(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'native.png'
            Image.new('RGB', (10,10)).save(path)
            project = {'requirement':REQUEST,'input_revision':1,'_directory':folder,
                       '_feature_poster':profile('posters', REQUEST)}
            with self.assertRaisesRegex(ValueError,'先核对游戏原模型'):
                host_prompt(project, '整图优化脸和动作', 'image_gen', {})
            prepared = host_prompt(project, '整图优化脸和动作', 'image_gen',
                                   {'referenced_image_paths':[str(path)]})
            exact = prepared['tool_arguments']['prompt']
            self.assertIn('不得用单独生成的人物和背景拼贴', exact)
            self.assertIn('不接受生图模型重写', exact)
            self.assertEqual(prepared['prompt_sha256'], hashlib.sha256(exact.encode()).hexdigest())

    def test_review_rejects_missing_evidence_wrong_pixels_and_prior_as_source(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'poster.png'
            image = Image.new('RGBA',(48,24),(83,95,110,255))
            image.save(path)
            box = [8,8,32,16]
            selection={'criteria':['locked_gameplay_ui']}
            quality={'criteria':[{'id':'locked_gameplay_ui','status':'satisfied'}],
                     'inspections':[{'kind':'baseline','sha256':'native'}]}
            baseline={'native':{'role':'reference'}}
            candidate={'file':str(path)}
            with self.assertRaisesRegex(ValueError,'feature_evidence'):
                validate_evidence(selection,baseline,candidate,quality)
            quality['feature_evidence']={'locked_gameplay_ui':dict(box=box,pixel_sha256='wrong',
                baseline_sha256='native',finding='材料列保持三种真实条目。')}
            with self.assertRaisesRegex(ValueError,'局部像素'):
                validate_evidence(selection,baseline,candidate,quality)
            quality['feature_evidence']['locked_gameplay_ui']['pixel_sha256']=hashlib.sha256(image.crop(box).tobytes()).hexdigest()
            with self.assertRaisesRegex(ValueError,'游戏原始依据'):
                validate_evidence(selection,{'native':{'role':'previous_candidate'}},candidate,quality)
            validate_evidence(selection,baseline,candidate,quality)
