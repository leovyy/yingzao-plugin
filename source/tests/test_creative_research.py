import copy
import unittest
from tests import test_host_image_prompt as host_fixture
from tests.research_fixture import sources,visual
from workflow_context import prepare,search,design,consume
from reference_grounding import validate_ready
from prompt_engine import host_prompt


# 原有强制联网契约仍覆盖旧回执。
class CreativeResearchTests(unittest.TestCase):
    def old_context(self):
        # 把持久记录还原为 0.7.42 的策略，单独回归旧任务的完整强校验。
        import json
        row=prepare(self.f.app,self.requirement,'image',self.pid,research='required')
        row.pop('research_required')
        row.update(research_policy=1)
        with self.f.app.connection() as db:
            db.execute('UPDATE plugin_workflow_context SET document=? WHERE id=?',(json.dumps(row),row['id']))
        return row

    def setUp(self):
        self.fixture=host_fixture.HostPromptTests();self.fixture.setUp();self.addCleanup(self.fixture.doCleanups)
        self.f=self.fixture
        self.requirement='重设计奇迹MU称号玖哥，盘龙和玉玺，避免重复上一稿结构'
        self.pid=self.f.bridge.store.create(self.requirement)['id']
        self.context=self.old_context()
        self.f.bridge.store.change(self.pid,lambda p:p.update(api_plugin=dict(route='host_session',kind='image')))
        self.plan=dict(intent='重组主题与文字关系',choices=[],preserve=['准确文字'],avoid=['重复构图'],visual_design=visual('redesign'))

    def test_mandatory_search_rejects_waiver_and_failures_block_both_routes(self):
        with self.assertRaisesRegex(ValueError,'不允许not_required'):
            search(self.f.app,self.context['id'],'详细需求足够',[],status='not_required')
        for status in ('no_results','unavailable'):
            search(self.f.app,self.context['id'],'相关造型参考',[],status=status)
            with self.assertRaisesRegex(ValueError,'必须联网'):design(self.f.app,self.context['id'],self.plan)
            consume(self.f.app,self.pid,self.context['id'],self.requirement)
            for route in ('host_session','configured_api'):
                p=self.f.bridge.store.get(self.pid);p['api_plugin']['route']=route
                with self.assertRaisesRegex(ValueError,'必须联网'):validate_ready(p)
            # Recovery must prepare a new context after binding, without replaying work.
            self.context=self.old_context()

    def test_sources_and_visual_decisions_enter_actual_tool_prompt(self):
        search(self.f.app,self.context['id'],'dragon silhouette',sources())
        with self.assertRaisesRegex(ValueError,'visual_design'):
            design(self.f.app,self.context['id'],{k:v for k,v in self.plan.items() if k!='visual_design'})
        for change in ('unregistered_url','irrelevant','too_many_symbols'):
            plan=copy.deepcopy(self.plan)
            if change=='unregistered_url':plan['visual_design']['web_choices'][0]['url']='https://example.org/unread'
            elif change=='irrelevant':plan['visual_design']['web_choices'][0]['use']=False
            else:plan['visual_design']['symbols']=['龙','玺','星','冠']
            with self.assertRaises(ValueError):design(self.f.app,self.context['id'],plan)
        design(self.f.app,self.context['id'],self.plan)
        consume(self.f.app,self.pid,self.context['id'],self.requirement)
        p=self.f.bridge.store.get(self.pid)
        p['_directory']=str(self.f.bridge.store.directory(self.pid))
        result=host_prompt(p,'采用不对称环抱轮廓','image_gen.imagegen',dict(transparent_background=True))
        self.assertIn(sources()[0]['url'],result['tool_arguments']['prompt'])
        self.assertIn(self.plan['visual_design']['structural_change'],result['prompt'])
        self.assertIn('非插件独立抓取',result['prompt'])
        p['requirement']='更正为神剑主题'
        with self.assertRaisesRegex(ValueError,'过期'):validate_ready(p)

    def test_legacy_receipts_remain_readable_and_title_review_checks_structure(self):
        from creative_research import validate_research
        validate_research(dict(web_search=dict(status='not_required')))
        from design_self_review import criteria
        p=self.f.bridge.store.get(self.pid);p['api_plugin']['design_self_review']=True
        names={n for n,_ in criteria(p)}
        self.assertTrue({'design_theme','design_composition','design_differentiation','design_feedback'}<=names)


if __name__=='__main__':unittest.main()
