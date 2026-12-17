import json,tempfile,unittest
from pathlib import Path
from agent_request import begin,optimize,evidence,audit,hook,CATEGORIES

class RequestTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
    def assessment(self,required=()):
        return {k:dict(required=k in required,reason='按本轮真实任务确定适用性') for k in CATEGORIES}
    def test_idempotence_and_changed_message_rejected(self):
        row=begin(self.root,'s','t','main','保留原图，不上传')
        self.assertEqual(row,begin(self.root,'s','t','main','保留原图，不上传'))
        with self.assertRaises(ValueError):begin(self.root,'s','t','main','变更原义')
        self.assertFalse(audit(self.root)['all_complete'])
    def test_required_sources_and_unavailable_remain_gap(self):
        row=begin(self.root,'s','t','a','核对最新接口');ident=row['id']
        optimize(self.root,ident,'核对官方接口并修复，保留授权边界',self.assessment(('source','web')))
        file=self.root/'code.py';file.write_text('known bytes')
        evidence(self.root,ident,'source',str(file),'读取实现')
        evidence(self.root,ident,'web','','网络不可用',outcome='unavailable')
        check=audit(self.root,ident)['requests'][0]
        self.assertEqual(check['missing'],['web']);self.assertEqual(check['unavailable'],['web'])
        evidence(self.root,ident,'web','https://developers.openai.com/plugins/build/plugins','核对了钩子信任约束','plugin hooks')
        check=audit(self.root,ident)
        self.assertTrue(check['all_complete'])
        self.assertEqual(check['requests'][0]['evidence'][-1]['verification'],'host_search_reported_not_independently_observed')
    def test_agents_separate_and_observation_is_not_research(self):
        a=begin(self.root,'s','t','a','检索');b=begin(self.root,'s','t','b','检索')
        optimize(self.root,a['id'],'检索官方资料',self.assessment(('web',)))
        hook(self.root,dict(hook_event_name='PostToolUse',session_id='s',turn_id='t',agent_id='a',tool_use_id='one',tool_name='Bash',tool_response={'secret':'never store'}))
        checks=audit(self.root,session_id='s');self.assertFalse(checks['all_complete'])
        found=next(r for r in checks['requests'] if r['id']==a['id'])
        self.assertEqual(found['missing'],['web']);self.assertEqual(len(found['observed_tool_calls']),1)
        self.assertNotIn('never store',json.dumps(checks))
        self.assertEqual(checks['audit_scope'],'recorded_agents_only')
    def test_hook_injects_rules_does_not_fake_optimization(self):
        event=dict(hook_event_name='UserPromptSubmit',session_id='s',turn_id='t',prompt='测试')
        output=hook(self.root,event)
        self.assertIn('plugin_request',output['hookSpecificOutput']['additionalContext'])
        self.assertEqual(audit(self.root)['requests'],[])
        self.assertNotIn('优化后执行提示词',output['hookSpecificOutput']['additionalContext'])
        self.assertIn('简单问题直接回答',output['hookSpecificOutput']['additionalContext'])
        self.assertNotIn('systemMessage',output)
    def test_secrets_redacted_and_invalid_evidence_rejected(self):
        row=begin(self.root,'s','t','a','api_key=top-secret sk-12345678901234567890')
        self.assertNotIn('top-secret',row['requirement']);self.assertNotIn('sk-123456',row['requirement'])
        with self.assertRaises(ValueError):evidence(self.root,row['id'],'web','https://key:secret@example.com','x')
        with self.assertRaises(ValueError):optimize(self.root,row['id'],'x',{})

if __name__=='__main__':unittest.main()
