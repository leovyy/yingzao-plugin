import unittest
from unittest.mock import patch
from image_skill_guidance import guidance,metadata
from prompt_quality import image_prompt
from prompt_engine import record_execution

class ImageSkillGuidanceTests(unittest.TestCase):
    def test_compiled_rules_keep_user_text_and_do_not_call_or_select_provider(self):
        task=dict(spec=dict(prompt='剑开天门，冰白字，少装饰',prompt_mode='compiled'))
        with patch('robot.Provider.image',side_effect=AssertionError('no model')):
            text=image_prompt(task);record=record_execution(task,text)
        self.assertIn(task['spec']['prompt'],text)
        self.assertIn('身份、风格、布局或编辑底图',text)
        self.assertEqual([s['name'] for s in record['image_skill_guidance']['sources']],['imagegen','baoyu-image-gen'])
        self.assertTrue(record['image_skill_guidance']['rules_applied'])
        self.assertEqual(len(record['image_skill_guidance']['sha256']),64)

    def test_original_mode_does_not_inject_rules(self):
        task=dict(spec=dict(prompt='原文',prompt_mode='original'))
        self.assertEqual(guidance(task),'')
        self.assertFalse(metadata(task)['rules_applied'])
        self.assertNotIn('本地制作规则',image_prompt(task))

if __name__=='__main__':unittest.main()
