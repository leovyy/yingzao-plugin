"""Offline integration checks: real ledgers, controlled transports, no credentials."""
import hashlib,io,json,os,tempfile,threading,time,unittest,uuid,zipfile
from pathlib import Path
from unittest.mock import Mock,patch
from PIL import Image
from workbench_core import Workbench
from robot import Robot,configured_config
from task_queue import TaskQueue
from task_review import state,complete_agent
from pixel_contract import transform,verify,apply
from workflow_admission import acquire,release,configure,snapshot
from work_library import compile_plan,default_plan

def png(size=(16,16),color=(25,45,90,128)):
    image=Image.new('RGBA',size,color);image.putpixel((0,0),(91,82,73,0));out=io.BytesIO();image.save(out,'PNG');return out.getvalue()

class UpgradeTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.app=Workbench(self.tmp.name)
        self.pid=self.app.store.create('一个透明按钮')['id']
        self.app.store.add_asset(self.pid,dict(name='按钮',prompt='一个透明按钮',kind='button',size='auto',delivery_size='16x16',transparent=True))
        self.aid=self.app.store.get(self.pid)['assets'][0]['id']
    def imported(self):
        from production_engine import import_result
        path=self.app.root/'input.png';path.write_bytes(png());import_result(self.app.store,self.pid,self.aid,path)
        return self.app.store.get(self.pid)
    def args(self,status='satisfied'):
        current=state(self.app,self.pid)
        return dict(project_id=self.pid,fingerprint=current['fingerprint'],reviewer=dict(kind='agent',name='offline controlled reviewer',tool='fixture.view',model=None),judgments=[dict(id=i['id'],sha256=i['sha256'],assessment=dict(criteria=[dict(criterion_id=c['criterion_id'],status=status,evidence='当前原尺寸图中逐项核对的证据') for c in i['criteria']])) for i in current['items']])
    def test_entry_gates_preserve_saved_files_and_native_mcp(self):
        from agent_delivery import binding,configure as bind,deliver_next
        from connected_text_model import settings,configure as connect
        saved=self.app.root/'chat-model.json';saved.write_text('{"enabled":true,"model":"old"}')
        target=self.app.root/'codex-delivery.json';target.write_text('{"thread_id":"old"}')
        with patch('subprocess.Popen') as popen,patch('subprocess.run') as run:
            self.assertFalse(settings(self.app.root)['enabled']);self.assertEqual(binding(self.app.root),{});self.assertFalse(deliver_next(self.app))
            with self.assertRaises(ValueError):connect(self.app.root)
            with self.assertRaises(ValueError):bind(self.app.root,'')
            popen.assert_not_called();run.assert_not_called()
        self.assertTrue(json.loads(saved.read_text())['enabled']);self.assertEqual(json.loads(target.read_text())['thread_id'],'old')
        count=len(self.app.store.list())
        denied=self.app.operation('create_project',dict(requirement='不创建停用入口任务',backend='connected_model'))
        self.assertEqual(denied['status'],'failed');self.assertEqual(len(self.app.store.list()),count)
        from production_host_bridge import tools
        self.assertTrue({'next_workbench_request','complete_workbench_request'}<={t['name'] for t in tools()})
    def test_local_transform_preserves_alpha_outside_and_invisible_rgb(self):
        original=png();selection=dict(box=[4,4,12,12],size=[16,16])
        for op,extra in [('grayscale',{}),('recolor',{'color':[4,200,19]}),('darken',{'factor':.4})]:
            spec=dict(operation=op,selection=selection,**extra);data,proof=transform(original,spec)
            self.assertTrue(all(c['status']=='satisfied' for c in verify(original,data,spec)))
            image=Image.open(io.BytesIO(data));self.assertEqual(image.getpixel((0,0)),(91,82,73,0))
            image.putpixel((4,4),(0,0,0,255));bad=io.BytesIO();image.save(bad,'PNG')
            self.assertTrue(any(c['status']=='not_satisfied' for c in verify(original,bad.getvalue(),spec)))
    def test_local_edit_is_versioned_idempotent_and_workflow_selects_real_adapter(self):
        project=self.imported();original=project['assets'][0]['current_version']
        spec=dict(operation='grayscale',selection=dict(box=[0,0,16,16],size=[16,16]))
        first=apply(self.app.store,self.pid,self.aid,spec,'gray-once');second=apply(self.app.store,self.pid,self.aid,spec,'gray-once')
        self.assertEqual(first['version_id'],second['version_id']);self.assertTrue(second['reused']);self.assertEqual(len(self.app.store.get(self.pid)['assets'][0]['versions']),2)
        self.app.store.change(self.pid,lambda p:p['assets'][0].update(pixel_edit=spec))
        self.assertIn('local_pixels',[n['unit'] for n in default_plan(self.app.store.get(self.pid))['nodes']])
        from delivery_validation import inspect_asset
        p=self.app.store.get(self.pid);report=inspect_asset(self.app.store,p,p['assets'][0]);self.assertEqual(report['technical_status'],'satisfied')
    def test_agent_completion_never_writes_human_approval_and_archive_is_bound(self):
        self.imported();args=self.args();result=complete_agent(self.app,args,'agent-final')
        self.assertEqual(result['outcome'],'satisfied');p=self.app.store.get(self.pid);self.assertFalse(p['assets'][0]['locked']);self.assertNotIn('human_approval',p['assets'][0])
        self.assertEqual(state(self.app,self.pid)['status'],'completed')
        from production_engine import export_pack
        exported=export_pack(self.app.store,self.pid,self.app.root/'agent-export')
        self.assertTrue(Path(exported).is_dir())
        with zipfile.ZipFile(self.app.file(result['archive_id'])) as z:self.assertFalse(json.loads(z.read('manifest.json'))['human_accepted'])
        self.assertTrue(complete_agent(self.app,args,'agent-final')['reused'])
        self.app.file(result['archive_id']).write_bytes(b'corrupt');self.assertNotEqual(state(self.app,self.pid)['status'],'completed')
    def test_agent_unmet_and_unknown_can_end_without_claiming_satisfied(self):
        self.imported();result=complete_agent(self.app,self.args('uncertain'),'unknown')
        self.assertEqual(result['outcome'],'uncertain');self.assertEqual(state(self.app,self.pid)['status'],'completed')
        from production_engine import export_pack
        with self.assertRaises(ValueError):export_pack(self.app.store,self.pid,self.app.root/'must-not-export')
    def test_declared_pixel_checks_reject_color_fake_alpha_and_dirty_white(self):
        self.imported();p=self.app.store.get(self.pid);asset=p['assets'][0];source=asset['current_version']
        receipt=self.app.operation('set_pixel_checks',dict(project_id=self.pid,asset_id=self.aid,expected_revision=asset['revision'],
            contract=dict(grayscale_boxes=[[0,0,16,16]],white_boxes=[[4,4,8,8]],source_version_id=source,preserve_alpha=True,unchanged_boxes=[[0,0,1,1]])))
        self.assertEqual(receipt['status'],'completed',receipt)
        from delivery_validation import inspect_asset
        p=self.app.store.get(self.pid);checks=inspect_asset(self.app.store,p,p['assets'][0])
        failed={c['check_id'] for c in checks['blocking']}
        self.assertIn('grayscale_box_0',failed);self.assertIn('white_box_0',failed)
        # An opaque checkerboard on a transparent canvas still has alpha; the
        # bound alpha equality detects this failure without aesthetic guessing.
        image=Image.open(io.BytesIO(png()));image.putpixel((0,0),(255,255,255,255));out=io.BytesIO();image.save(out,'PNG')
        from pixel_contract import delivery_checks
        self.assertTrue(any(c['check_id']=='declared_alpha_preservation' and c['status']=='not_satisfied' for c in delivery_checks(self.app.store,p,p['assets'][0],out.getvalue())))
    def test_stale_or_missing_criteria_cannot_finish_agent_review(self):
        self.imported();args=self.args();args['judgments'][0]['assessment']['criteria']=[]
        with self.assertRaises(ValueError):complete_agent(self.app,args,'incomplete')
        args=self.args();self.app.store.change(self.pid,lambda p:p.update(input_revision=p['input_revision']+1))
        with self.assertRaisesRegex(ValueError,'变化'):complete_agent(self.app,args,'stale')
    def test_workflow_admission_does_not_consume_image_capacity(self):
        configure(self.app,2);other=Workbench(self.tmp.name)
        self.assertTrue(acquire(self.app,'a'));self.assertTrue(acquire(other,'b'));self.assertTrue(acquire(other,'c'))
        self.assertEqual(snapshot(other)['active'],3);release(self.app,'a');self.assertTrue(acquire(other,'c'))
        plan=compile_plan(dict(concurrency=2,nodes=[dict(id='brief',unit='brief')]),self.pid)
        self.assertEqual(plan['concurrency'],2)
        with self.assertRaises(ValueError):compile_plan(dict(concurrency=0,nodes=[dict(id='brief',unit='brief')]),self.pid)
    def test_multiple_workflows_overlap_without_a_task_limit_or_duplicate_projects(self):
        from workflow_engine import start_many,start,runs,set_plan,_execute
        configure(self.app,2);gate=threading.Event();self.addCleanup(gate.set)
        entered=[];guard=threading.Lock()
        pids=[self.app.store.create('并发验证 '+str(i))['id'] for i in range(3)]
        from creation_workflows import set_recipe
        for pid in pids:
            set_recipe(self.app.store,pid,'image')
            set_plan(self.app,pid,dict(nodes=[dict(id='brief',unit='brief')]))
        def execute(app,run,node):
            with guard:entered.append(node['project_id'])
            gate.wait(5)
            return _execute(app,run,node)
        try:
            with patch('workflow_engine._execute',side_effect=execute),patch('workflow_engine._model_route',return_value=('host_session','fixed')):
                receipts=start_many(self.app,pids)
                self.assertEqual(len(receipts['tasks']),3)
                self.assertTrue(all(r['status']=='running' for r in receipts['tasks']),receipts)
                deadline=time.monotonic()+3
                while len(entered)<3 and time.monotonic()<deadline:time.sleep(.01)
                self.assertEqual(len(entered),3);self.assertEqual(snapshot(self.app)['active'],3)
                with self.assertRaisesRegex(ValueError,'已有活动'):start(self.app,pids[0])
                gate.set()
                for thread in self.app.workflow_threads:thread.join(6)
            self.assertEqual(set(entered),set(pids));self.assertTrue(all(r['status']=='completed' for r in runs(self.app)))
            self.assertEqual(snapshot(self.app)['active'],0)
        finally:
            gate.set();self.app.closed.set()
            for thread in getattr(self.app,'workflow_threads',[]):thread.join(6)
    def test_orphaned_configured_job_blocks_replay_and_delegation_is_project_bound(self):
        from configured_production import tracked_job,save_job,request_design
        from workflow_admission import require_delegation
        tracked_job(self.app,self.pid)
        job=dict(id='old',project_id=self.pid,status='running',owner=dict(pid=99999999,stamp='old'))
        save_job(self.app,job)
        self.assertEqual(tracked_job(self.app,self.pid)['status'],'needs_reconciliation')
        with self.assertRaisesRegex(ValueError,'原执行进程'):request_design(self.app,dict(project_id=self.pid),'new')
        from workflow_engine import save
        run=dict(id='r',project_id=self.pid,status='running',control='resume',plan=dict(nodes=[dict(id='g',unit='generate',project_id=self.pid)]),nodes=dict(g=dict(status='running')))
        save(self.app,run);acquire(self.app,'r:g')
        require_delegation(self.app,'r:g',self.pid,'r-g')
        with self.assertRaisesRegex(ValueError,'不匹配'):require_delegation(self.app,'r:g','other-project','r-g')
    def test_production_original_mode_preserves_text_and_applies_painting_baseline(self):
        from production_engine import ProjectRunner
        prompt='  保留原文\n三个杯子，右边留白。  '
        config=configured_config({'OPENAI_API_KEY':'SYNTHETIC','IMAGE_ROBOT_TEXT_MODE':'local'})
        provider=Mock();provider.image.return_value=(png(),{})
        self.app.store.change(self.pid,lambda p:(p['settings'].update(mode='live',prompt_mode='original',organize_prompt=False,review=False),p['assets'][0].update(prompt=prompt)))
        runner=ProjectRunner(self.app.store,Robot(self.app.root,provider=provider,config=config,recover=False))
        task=runner._task(self.app.store.get(self.pid),'上层不应发出的编译文字','auto',[],self.aid)
        runner.robot.generate(task['id'],True)
        from painting_baseline import apply
        self.assertEqual(provider.image.call_args.args[0], apply(prompt))
        provider.call.assert_not_called()
    def test_queue_two_tasks_reach_transport_together_and_callbacks_stay_separate(self):
        with patch.dict(os.environ,{'OPENAI_API_KEY':'SYNTHETIC','IMAGE_ROBOT_TEXT_MODE':'local'},clear=True):
            provider=Mock();barrier=threading.Barrier(2);release_gate=threading.Event();entered=[]
            def image(prompt,*a,**k):
                entered.append(prompt);barrier.wait(3);release_gate.wait(3);return png(),{}
            provider.image.side_effect=image;robot=Robot(self.app.root/'queue',provider=provider);events=[];queue=TaskQueue(robot.root,events.append,max_workers=2)
            self.addCleanup(queue.close,True);self.addCleanup(release_gate.set)
            tasks=[robot.plan(dict(prompt='cup '+str(i),mode='live',consent_external=True,max_images=1,max_revisions=0)) for i in range(2)]
            for task in tasks:queue.submit(robot,task['id'])
            deadline=time.monotonic()+3
            while len(entered)<3 and time.monotonic()<deadline:time.sleep(.01)
            self.assertEqual(len(entered),2,'两个请求应同时进入实际执行')
            queue.cancel(tasks[0]['id']);release_gate.set()
            deadline=time.monotonic()+4
            while queue._jobs and time.monotonic()<deadline:time.sleep(.01)
            self.assertFalse(queue._jobs);self.assertEqual(provider.image.call_count,2)
            for event in events:
                if 'task' in event:self.assertEqual(event['task_id'],event['task']['id'])
            self.assertEqual(robot.get(tasks[1]['id'])['status'],'awaiting_review')

    def test_mode_changes_do_not_raise_budget_and_queued_work_blocks_changes(self):
        from execution_policy import set_mode
        from production_budget import ProjectBudget
        from configured_production import save_job
        budget=ProjectBudget(self.app.store,self.pid);budget.configure(max_images=1,max_calls=3)
        revision=self.app.store.get(self.pid)['input_revision']
        set_mode(self.app,self.pid,'original',revision)
        self.assertEqual(budget.snapshot()['limits']['max_images'],1)
        settings=self.app.store.get(self.pid)['settings']
        self.assertFalse(settings['organize_prompt']);self.assertFalse(settings['review'])
        from production_store import _process_state
        save_job(self.app,dict(id='queued',project_id=self.pid,status='queued',owner=dict(pid=os.getpid(),stamp=_process_state(os.getpid())[1])))
        with self.assertRaisesRegex(ValueError,'仍在执行'):
            set_mode(self.app,self.pid,'reviewed',self.app.store.get(self.pid)['input_revision'])
        self.assertEqual(self.app.store.get(self.pid)['settings']['prompt_mode'],'original')

    def test_reconcile_never_releases_unknown_or_reserved_requests(self):
        from configured_production import save_job,reconcile_job
        from production_budget import ProjectBudget
        save_job(self.app,dict(id='interrupted',project_id=self.pid,status='needs_reconciliation'))
        budget=ProjectBudget(self.app.store,self.pid);budget.reserve('prior','image')
        with self.assertRaisesRegex(ValueError,'未知请求'):reconcile_job(self.app,self.pid,'已查看原返')
        budget.fail('prior','unknown')
        with self.assertRaisesRegex(ValueError,'未知请求'):reconcile_job(self.app,self.pid,'已查看原返')
        self.assertEqual(budget.snapshot()['unknown_outcomes'],1)
        budget.finish('prior',{})
        result=reconcile_job(self.app,self.pid,'原请求已返回，图片与额度记录已核对')
        self.assertEqual(result['model_calls'],0);self.assertEqual(budget.snapshot()['calls'],1)

    def test_native_review_crops_preserve_pixel_coordinates_and_slot_count(self):
        from pixel_contract import review_crops
        data=png();asset=dict(region_edit=dict(selection=dict(box=[2,3,9,11])),pixel_checks=dict(white_boxes=[[2,3,9,11],[0,0,1,1]]))
        views=review_crops(data,asset,2)
        self.assertEqual(len(views),2);self.assertEqual(Image.open(io.BytesIO(views[0]['data'])).size,(7,8))
        self.assertEqual(Image.open(io.BytesIO(views[1]['data'])).getpixel((0,0)),(91,82,73,0))
        self.assertEqual(views[0]['scale'],1);self.assertEqual(review_crops(data,asset,0),[])

    def test_unknown_process_creation_does_not_free_active_permit(self):
        configure(self.app,1);self.assertTrue(acquire(self.app,'held'))
        with patch('workflow_admission._process_state',return_value=(True,None)):
            self.assertTrue(acquire(self.app,'other'))
            self.assertEqual(snapshot(self.app)['active'],2)
        release(self.app,'held')

    def test_large_pending_queue_snapshot_retains_every_unfinished_entry(self):
        queue=TaskQueue(self.app.root/'large-queue',max_workers=1);self.addCleanup(queue.close,True)
        with queue._condition:
            queue._records={str(i):dict(task_id=str(i),status='queued') for i in range(2100)}
            queue._records.update({'finished-'+str(i):dict(task_id='finished-'+str(i),status='completed') for i in range(2100)})
            _,rows=queue._capture_locked()
        self.assertEqual(sum(row['status']=='queued' for row in rows),2100)
        self.assertEqual(sum(row['status']=='completed' for row in rows),2000)

    def test_delegated_worker_accepts_waiting_parent_without_double_admission(self):
        from workflow_engine import save
        from workflow_admission import require_delegation
        run=dict(id='parent',project_id=self.pid,status='running',control='resume',plan=dict(nodes=[dict(id='g',unit='generate',project_id=self.pid)]),nodes=dict(g=dict(status='waiting')))
        save(self.app,run);acquire(self.app,'parent:g')
        require_delegation(self.app,'parent:g',self.pid,'parent-g')
        self.assertEqual(snapshot(self.app)['active'],1)

    def test_workflow_agent_final_review_uses_permit_and_can_finish_real_ledger(self):
        from workflow_engine import start_many,runs,set_plan,_model_route
        from creation_workflows import set_recipe
        from task_review import complete_agent
        pids=[self.app.store.create('完整产物 '+str(i))['id'] for i in range(2)]
        # Both projects contain actual local immutable images; no model calls.
        for pid in pids:
            set_recipe(self.app.store,pid,'image')
            self.app.store.add_asset(pid,dict(name='按钮',prompt='一个透明按钮',kind='button',size='auto',delivery_size='16x16',transparent=True))
            aid=self.app.store.get(pid)['assets'][0]['id']
            from production_engine import import_result
            path=self.app.root/(pid+'.png');path.write_bytes(png());import_result(self.app.store,pid,aid,path)
            self.app.store.change(pid,lambda p:p.update(production_backend='configured_api'))
            set_plan(self.app,pid,dict(nodes=[dict(id='existing',unit='current_images')]))
        configure(self.app,1);entered=[]
        def review(app,pid,**kwargs):
            self.assertGreaterEqual(snapshot(app)['active'],1)
            current=state(app,pid,review_workflow=kwargs['review_workflow'])
            self.assertFalse(current['execution_blockers'],current)
            self.assertTrue(state(app,pid)['execution_blockers'],'外部不能越过正在终审的流程')
            args=dict(project_id=pid,fingerprint=current['fingerprint'],reviewer=dict(kind='agent',name='controlled',tool='offline'),
                judgments=[dict(id=i['id'],sha256=i['sha256'],assessment=dict(criteria=[dict(criterion_id=c['criterion_id'],status='satisfied',evidence='受控像素证据') for c in i['criteria']])) for i in current['items']])
            entered.append(pid)
            return complete_agent(app,args,'workflow-final-'+pid,review_workflow=kwargs['review_workflow'])
        try:
            with patch('workflow_engine._model_route',return_value=('configured_api','fixed')),patch('task_review.run_agent_review',side_effect=review):
                start_many(self.app,pids)
                for thread in self.app.workflow_threads:thread.join(8)
            self.assertEqual(set(entered),set(pids));self.assertTrue(all(r['status']=='completed' for r in runs(self.app)),runs(self.app))
            self.assertEqual(snapshot(self.app)['active'],0)
            for pid in pids:self.assertEqual(state(self.app,pid)['status'],'completed')
        finally:
            self.app.closed.set()
            for thread in self.app.workflow_threads:thread.join(5)

    def test_review_cannot_bypass_running_nodes_or_change_frozen_config(self):
        from workflow_engine import save
        from task_review import run_agent_review
        self.imported();self.app.store.change(self.pid,lambda p:p.update(production_backend='configured_api'))
        run=dict(id='incomplete',project_id=self.pid,status='running',control='resume',reviewing=True,bindings={self.pid:self.app.store.get(self.pid)['input_revision']},
            owner=dict(pid=os.getpid(),started=None),nodes=dict(g=dict(status='waiting')))
        save(self.app,run)
        with self.assertRaisesRegex(ValueError,'尚未进入终审'):state(self.app,self.pid,review_workflow='incomplete')
        run['status']='completed';save(self.app,run)
        with patch('configured_production.configuration',return_value=({'model':'changed'},{})),patch('robot.Provider') as provider:
            with self.assertRaisesRegex(ValueError,'配置已变化'):run_agent_review(self.app,self.pid,expected_configuration='old')
            provider.assert_not_called()

    def test_unknown_review_reservation_blocks_external_completion(self):
        from production_budget import ProjectBudget
        self.imported();args=self.args()
        budget=ProjectBudget(self.app.store,self.pid);budget.reserve('unknown-review','vision');budget.fail('unknown-review','unknown')
        self.assertTrue(state(self.app,self.pid)['execution_blockers'])
        with self.assertRaisesRegex(ValueError,'未知请求'):complete_agent(self.app,args,'cannot-finish')

    def test_explicit_workflow_api_selection_is_not_overridden_by_connected_host(self):
        from workflow_engine import start,runs
        from creation_workflows import set_recipe
        pid=self.app.store.create('一个完整杯子')['id'];set_recipe(self.app.store,pid,'image')
        config=configured_config({'OPENAI_API_KEY':'SYNTHETIC','IMAGE_ROBOT_TEXT_MODE':'responses'})
        try:
            with patch('configured_production.configuration',return_value=({'OPENAI_API_KEY':'SYNTHETIC'},config)),patch('host_connections.connections',return_value=[dict(id='text-only')]),patch('workflow_engine._execute',return_value=dict(outputs=[])),patch('task_review.run_agent_review',return_value=dict(status='completed',outcome='uncertain')):
                start(self.app,pid,backend='configured_api')
                for thread in self.app.workflow_threads:thread.join(5)
            self.assertEqual(runs(self.app,pid)[0]['route'],'configured_api')
            self.assertEqual(self.app.store.get(pid)['production_backend'],'configured_api')
        finally:
            self.app.closed.set()
            for thread in self.app.workflow_threads:thread.join(5)

    def test_configured_projects_reach_image_transport_concurrently_without_duplicate_start(self):
        from configured_production import request_design,tracked_job
        from creation_workflows import set_recipe
        from execution_policy import set_mode
        config=configured_config({'OPENAI_API_KEY':'SYNTHETIC','IMAGE_ROBOT_TEXT_MODE':'responses'})
        pids=[self.app.store.create('  独立原文 '+str(i)+'  ')['id'] for i in range(3)]
        for pid in pids:
            set_recipe(self.app.store,pid,'image')
            set_mode(self.app,pid,'original',self.app.store.get(pid)['input_revision'])
            self.app.store.change(pid,lambda p:p.update(review_policy='human'))
        configure(self.app,2);gate=threading.Event();entered=[];lock=threading.Lock()
        def image(prompt,*args,**kwargs):
            with lock:entered.append(prompt)
            gate.wait(6);return png(),{}
        try:
            with patch('configured_production.configuration',return_value=({'OPENAI_API_KEY':'SYNTHETIC'},config)),patch('robot.Provider.image',side_effect=image) as transport:
                for i,pid in enumerate(pids):request_design(self.app,dict(project_id=pid,backend='configured_api',background=True),'op-'+str(i))
                request_design(self.app,dict(project_id=pids[0],backend='configured_api',background=True),'duplicate')
                deadline=time.monotonic()+4
                while (len(entered)<2 or snapshot(self.app)['active']<3) and time.monotonic()<deadline:time.sleep(.01)
                self.assertEqual(len(entered),2);self.assertEqual(snapshot(self.app)['active'],3)
                self.assertEqual(sorted(tracked_job(self.app,pid)['status'] for pid in pids),['running','running','running'])
                gate.set()
                deadline=time.monotonic()+8
                while self.app.workers and time.monotonic()<deadline:time.sleep(.01)
                self.assertFalse(self.app.workers);self.assertEqual(transport.call_count,3)
            from painting_baseline import apply
            self.assertEqual(set(entered),{apply(self.app.store.get(pid)['requirement']) for pid in pids})
            for pid in pids:
                self.assertEqual(tracked_job(self.app,pid)['status'],'needs_review')
                self.assertEqual(len(self.app.store.get(pid)['design_versions']),1)
        finally:
            gate.set();self.app.closed.set()
            for worker in list(self.app.workers):worker.join(5)

class ImageAttemptTests(unittest.TestCase):
    setUp=UpgradeTests.setUp
    def test_host_operation_retry_preserves_failure_and_supports_design_and_asset(self):
        from execution_backend import HostJobBroker,context
        from image_attempts import configured_retry
        broker=HostJobBroker(self.app.root)
        config=configured_config({'OPENAI_API_KEY':'SYNTHETIC','IMAGE_ROBOT_TEXT_MODE':'local'})
        for is_design in (False,True):
            if is_design:self.pid=self.app.store.create('完整作品')['id']
            p=self.app.store.get(self.pid);asset=p['assets'][0] if not is_design else None
            binding=dict(input_revision=p['input_revision'],asset_id=asset['id'] if asset else None,asset_revision=asset['revision'] if asset else None,version_id=None)
            # Missing capability is a durable not-sent operation, never an API fallback.
            job=broker.submit(context('host_session',session_id='fixture',capabilities=['text'],max_calls=8,max_images=3),'host-run-'+str(is_design),self.pid,'image',dict(prompt='原图片步骤，不重编排',size='auto',images=[],binding=binding),idempotency_key='original-'+str(is_design))
            self.assertEqual(job['status'],'failed');self.assertEqual(job['failure']['code'],'host_capability')
            with patch('configured_production.configuration',return_value=({'OPENAI_API_KEY':'SYNTHETIC'},config)),patch('robot.Provider.image',return_value=(png(),{})) as image:
                result=configured_retry(self.app,self.pid,job['id'],'explicit','用户明确选择内部图片服务')
                again=configured_retry(self.app,self.pid,job['id'],'explicit','用户明确选择内部图片服务')
            image.assert_called_once();self.assertTrue(again['reused']);self.assertEqual(result['operation_id'],job['id'])
            p=self.app.store.get(self.pid);v=p['design_versions'][-1] if is_design else p['assets'][0]['versions'][-1]
            self.assertEqual(v['provenance']['operation_id'],job['id']);self.assertEqual(broker.get(job['id'])['status'],'failed')
    def prepared_failure(self,reference=False,outcome='rejected'):
        import connected_quality as q
        if reference:
            self.app.store.add_images(self.pid,[Image.open(io.BytesIO(png()))],role='target')
            p=self.app.store.get(self.pid);self.app.store.change(self.pid,lambda p:p['assets'][0].update(reference_ids=[p['attachments'][0]['id']]))
        job=q.prepare(self.app,self.pid,self.aid,'original-operation','fixture.image','fixture-model')
        if outcome!='not_sent':q.dispatch(self.app,self.pid,job['id'])
        q.fail(self.app,self.pid,job['id'],outcome,dict(code='permission',http_status=403,request_id='request-1'))
        return job
    def test_explicit_generation_and_edit_share_original_operation_without_text_replan(self):
        from image_attempts import configured_retry
        for with_ref in (False,True):
            if with_ref:
                self.pid=self.app.store.create('带参考的编辑')['id'];self.app.store.add_asset(self.pid,dict(name='按钮',prompt='透明按钮',kind='button',size='auto',delivery_size='16x16',transparent=True));self.aid=self.app.store.get(self.pid)['assets'][0]['id']
            parent=self.prepared_failure(with_ref)
            config=configured_config({'OPENAI_API_KEY':'SYNTHETIC','IMAGE_ROBOT_TEXT_MODE':'local'})
            with patch('configured_production.configuration',return_value=({'OPENAI_API_KEY':'SYNTHETIC'},config)),patch('robot.Provider.image',return_value=(png(),{})) as image,patch('provider_extras.edit_image',return_value=(png(),{})) as edit:
                receipt=configured_retry(self.app,self.pid,parent['id'],'retry-1','用户显式选择内部图片服务')
                again=configured_retry(self.app,self.pid,parent['id'],'retry-1','用户显式选择内部图片服务')
            self.assertEqual(receipt['operation_id'],'original-operation');self.assertTrue(again['reused']);self.assertEqual(image.call_count,int(not with_ref));self.assertEqual(edit.call_count,int(with_ref))
            p=self.app.store.get(self.pid);self.assertEqual(p['connected_image_jobs'][0]['failure']['http_status'],403);self.assertEqual(p['connected_image_jobs'][0]['status'],'rejected')
    def test_unknown_and_missing_configuration_never_dispatch(self):
        from image_attempts import configured_retry
        parent=self.prepared_failure(outcome='unknown')
        with patch('robot.Provider.image') as image:
            with self.assertRaises(ValueError):configured_retry(self.app,self.pid,parent['id'],'r','用户选择')
            image.assert_not_called()
        # A different fresh task exercises a known failure with no API setup.
        self.pid=self.app.store.create('未配置')['id'];self.app.store.add_asset(self.pid,dict(name='杯',prompt='杯',size='auto'));self.aid=self.app.store.get(self.pid)['assets'][0]['id'];parent=self.prepared_failure(outcome='not_sent')
        with patch('configured_production.configuration',return_value=({},dict(live_available=False))),patch('robot.Provider.image') as image:
            with self.assertRaisesRegex(ValueError,'未配置'):configured_retry(self.app,self.pid,parent['id'],'r','用户选择')
            image.assert_not_called()

if __name__=='__main__':unittest.main()
