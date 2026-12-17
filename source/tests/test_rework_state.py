"""Rework state overrides historical delivery without pretending to execute."""
import tempfile,unittest
from unittest.mock import patch
from workbench_core import Workbench
from rework_state import request,candidate_ready,candidate_binding,review_result
from animation_surface import current_status


class ReworkStateTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.app=Workbench(self.temp.name);self.pid=self.app.store.create('返工任务')['id']
        request(self.app,self.pid,'旧结果不满足要求','user-rework-1')
    def status(self,**kwargs):
        return current_status(self.app.store.get(self.pid),dict(status='production_complete'),{},**kwargs)
    def test_old_completed_is_overridden_and_request_is_idempotent(self):
        self.assertEqual(self.status()['status'],'rework_required')
        old=self.app.store.get(self.pid)['rework_request']
        self.assertEqual(request(self.app,self.pid,'duplicate','user-rework-1'),old)
        self.assertEqual(old['input_revision'],self.app.store.get(self.pid)['input_revision'])
    def test_only_real_commands_or_live_runs_are_busy(self):
        self.assertEqual(self.status(live_model=dict(status='executing'))['status'],'rework_running')
        self.assertEqual(self.status(live_model=dict(status='idle'))['status'],'rework_required')
        self.assertEqual(self.status(live_model=dict(status='closed'))['status'],'rework_required')
        self.app.store.change(self.pid,lambda p:p.update(pause_requested=True))
        self.assertEqual(self.status()['status'],'paused')
    def test_failure_and_unknown_never_fake_busy_or_completed(self):
        self.app.store.change(self.pid,lambda p:p['runs'].append(dict(id='failed',status='failed',started_at=p['rework_request']['requested_at']+1)))
        self.assertEqual(self.status()['status'],'failed')
        self.app.store.change(self.pid,lambda p:p['runs'].append(dict(id='unknown',status='uncertain')))
        self.assertEqual(self.status()['status'],'needs_reconciliation')
    def test_saved_candidate_is_pending_until_current_agent_review(self):
        with patch('rework_state.validate_goal',return_value=dict(ok=True,issues=[],artifacts=[{'kind':'fixture'}])):
            candidate_ready(self.app,self.pid,'user-rework-1',evidence={'saved_file':'actual-fixture'})
        self.assertEqual(self.status()['status'],'candidate_pending_review')
        self.app.store.change(self.pid,lambda p:review_result(p,'not_satisfied',dict(kind='agent'),1))
        self.assertEqual(self.status()['status'],'review_failed')
        self.app.store.change(self.pid,lambda p:review_result(p,'satisfied',dict(kind='agent'),2))
        self.assertEqual(self.status()['status'],'agent_completed')
        self.app.store.change(self.pid,lambda p:p.update(design_version='new-unreviewed'))
        self.assertEqual(self.status()['status'],'rework_required')
        with patch('rework_state.validate_goal',return_value=dict(ok=True,issues=[],artifacts=[{'kind':'fixture'}])):
            candidate_ready(self.app,self.pid,'user-rework-1',evidence={'saved_file':'new-fixture'})
        self.assertEqual(self.status()['status'],'candidate_pending_review')
    def test_new_materials_without_final_animation_cannot_be_final_candidate(self):
        self.app.store.change(self.pid,lambda p:(p.update(creation_workflow={'kind':'animation'}),p['settings'].update(title_animation={'frames':8})))
        with self.assertRaisesRegex(ValueError,'最终交付尚未齐备'):
            candidate_ready(self.app,self.pid,'user-rework-1',evidence={'delivery':{'directory':'some-material-pack'}})
        self.assertNotEqual(self.status()['status'],'candidate_pending_review')
    def test_real_static_stage_and_rejection_are_distinct_from_final_review(self):
        self.app.store.change(self.pid,lambda p:p.update(model_stage_review=dict(status='pending',phase='static_reference_match',
            at=p['rework_request']['requested_at']+1,evidence={'front.png':'a'*64},full_model_complete=False)))
        self.assertEqual(self.status()['status'],'stage_pending_review')
        self.app.store.change(self.pid,lambda p:p['model_stage_review'].update(status='rejected',reviewer_feedback='需实体肩甲'))
        self.assertEqual(self.status()['status'],'stage_review_failed')
        self.assertEqual(self.status(live_model=dict(status='executing'))['status'],'rework_running')
        self.assertEqual(self.app.store.get(self.pid)['rework_request']['review_status'],'pending')
    def test_model_empty_queue_with_active_coordinator_is_preparing_not_viewport_busy(self):
        self.app.store.change(self.pid,lambda p:p['runs'].append(dict(id='coordinator',status='running',stage='modeling')))
        self.assertEqual(self.status(live_model=dict(status='idle'))['status'],'rework_preparing')
        self.assertEqual(self.status(live_model=dict(status='executing'))['status'],'rework_running')
    def test_failed_viewport_is_not_hidden_by_active_coordinator(self):
        self.app.store.change(self.pid,lambda p:p['runs'].append(dict(id='coordinator',status='running',stage='modeling')))
        for rework in (True,False):
            if not rework:self.app.store.change(self.pid,lambda p:p.pop('rework_request',None))
            with self.subTest(rework=rework):
                self.assertEqual(self.status(owner_alive=True,live_model=dict(status='failed'))['status'],'failed')
                self.assertEqual(self.status(owner_alive=False,live_model=dict(status='failed'))['status'],'needs_reconciliation')
    def test_engine_integration_issue_is_not_offline_completion(self):
        request(self.app,self.pid,'交付形式错误','user-rework-2',integration_issue='当前引擎不消费动画图集')
        self.assertEqual(self.status()['status'],'integration_pending')
    def test_sidebar_selected_job_and_activity_share_effective_state(self):
        from configured_production import save_job
        from plugin_surface import snapshot
        save_job(self.app,dict(id='old',project_id=self.pid,status='production_complete'))
        with patch('api_plugin.status',return_value={}),patch('model_live_snapshot.snapshot',return_value=None):
            state=snapshot(self.app,self.pid)
        sidebar=next(p for p in state['projects'] if p['id']==self.pid)
        self.assertEqual(sidebar['production_status']['status'],'rework_required')
        self.assertEqual(state['production_status']['status'],'rework_required')
        self.assertEqual(state['job']['status'],'rework_required')
        self.assertEqual(state['project']['activity']['status'],'rework_required')

    def test_local_model_without_rework_shares_idle_failure_and_live_state(self):
        from plugin_surface import snapshot
        self.app.store.change(self.pid,lambda p:(p.pop('rework_request',None),p.update(phase='modeling')))
        for live_status,expected in [('idle','stage_ready'),('executing','running'),('failed','failed'),('needs_reconciliation','needs_reconciliation')]:
            with self.subTest(live_status=live_status),patch('api_plugin.status',return_value={}),patch('model_live_snapshot.snapshot',return_value=dict(status=live_status,completed_commands=3,queued_commands=0)):
                state=snapshot(self.app,self.pid)
                sidebar=next(p for p in state['projects'] if p['id']==self.pid)
                self.assertEqual(sidebar['production_status']['status'],expected)
                self.assertEqual(state['production_status']['status'],expected)
                self.assertEqual(state['project']['activity']['status'],expected)


if __name__=='__main__':unittest.main()
