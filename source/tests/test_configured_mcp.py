import json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from production_host_bridge import ProductionBridge,tools
from configured_mcp import _app

class ConfiguredMCPTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.bridge=ProductionBridge(Path(self.temp.name));self.addCleanup(self.bridge.close)
        with patch('api_settings.load_api_settings',side_effect=AssertionError('must not read')) as load:
            result=self.bridge.connect(['text','vision'],host={'id':'codex','name':'Codex'})
            self.assertFalse(result['api_settings_loaded']);load.assert_not_called()
        self.pid=self.bridge.store.create('墨舟原创卡框')['id']
        self.args=dict(project_id=self.pid,backend='configured_api',workflow_kind='image',max_images=1,max_calls=12,idempotency_key='stable-1')
    def start(self,**changes):
        return self.bridge.start_project(**dict(self.args,**changes))
    def test_schema(self):
        catalog={t['name']:t for t in tools()}
        self.assertIn('workflow_kind',catalog['start_project']['inputSchema']['properties'])
        self.assertIn('get_configured_project',catalog)
    @patch('configured_production.readiness',return_value={'configured_ready':True})
    @patch('configured_production.request_design',return_value={'status':'started','job_id':'original'})
    def test_dispatch_receipt_and_cross_connection_idempotency(self,dispatch,ready):
        first=self.start();self.assertEqual(first['job_id'],'original')
        other=ProductionBridge(Path(self.temp.name));self.addCleanup(other.close);other.connect(['text'])
        second=other.start_project(**self.args)
        self.assertTrue(second['idempotent']);dispatch.assert_called_once()
        state=self.bridge.get_configured_project(self.pid)
        self.assertEqual(state['budget']['limits']['max_images'],1)
        self.assertEqual(state['project']['creation_workflow']['kind'],'image')
        with self.assertRaises(ValueError):self.start(max_images=2)
        with self.assertRaises(ValueError):self.start(idempotency_key='other')
    def test_invalid_parameters_do_not_read_configuration(self):
        with patch('configured_production.readiness') as ready:
            for values in ({'assets':[]},{'references':[]},{'max_calls':True},{'workflow_kind':'bad'},{'idempotency_key':None}):
                with self.subTest(values=values),self.assertRaises(ValueError):self.start(**values)
            ready.assert_not_called()
    def test_unknown_claim_never_dispatches(self):
        app=_app(self.bridge)
        from execution_backend import digest
        inputs=dict(requirement=None,project_id=self.pid,title=None,style='',settings=None,max_calls=12,max_images=1,aesthetic_direction=None,workflow_kind='image')
        with app.connection() as db:
            db.execute('CREATE TABLE configured_mcp_starts(id TEXT PRIMARY KEY,fingerprint TEXT NOT NULL,project_id TEXT,receipt TEXT,created_at REAL NOT NULL)')
            db.execute('INSERT INTO configured_mcp_starts VALUES (?,?,?,?,?)',('stable-1',digest(inputs),self.pid,None,0))
        with patch('configured_production.request_design') as dispatch:
            self.assertEqual(self.start()['status'],'needs_reconciliation');dispatch.assert_not_called()
    @patch('configured_production.readiness',return_value={'configured_ready':False,'message':'未配置'})
    def test_unconfigured_no_project_or_dispatch(self,ready):
        before=len(self.bridge.store.list())
        with patch('configured_production.request_design') as dispatch:
            with self.assertRaisesRegex(ValueError,'未配置'):self.start()
            self.assertEqual(self.start()['status'],'not_started');dispatch.assert_not_called()
        self.assertEqual(len(self.bridge.store.list()),before)
    @patch('configured_production.readiness',return_value={'configured_ready':True})
    def test_dispatch_exception_keeps_original_job(self,ready):
        from configured_production import save_job
        def fail(app,args,job_id):
            save_job(app,dict(id=job_id,project_id=self.pid,status='needs_reconciliation'))
            raise TimeoutError('结果未知')
        with patch('configured_production.request_design',side_effect=fail) as dispatch:
            with self.assertRaises(TimeoutError):self.start()
            receipt=self.start();self.assertEqual(receipt['status'],'needs_reconciliation');dispatch.assert_called_once()
    def test_status_does_not_read_api(self):
        with patch('configured_production.configuration',side_effect=AssertionError('no API')):
            self.assertFalse(self.bridge.get_configured_project(self.pid)['automatic_replay'])
    def test_known_not_started_allows_explicit_correction(self):
        with patch('configured_production.readiness',return_value={'configured_ready':False,'message':'未配置'}):
            with self.assertRaises(ValueError):self.start()
        with patch('configured_production.readiness',return_value={'configured_ready':True}),patch('configured_production.request_design',return_value={'status':'started'}) as dispatch:
            self.assertEqual(self.start()['status'],'not_started');dispatch.assert_not_called()
            self.assertEqual(self.start(idempotency_key='explicit-correction')['status'],'started');dispatch.assert_called_once()
    @patch('configured_production.readiness',return_value={'configured_ready':True})
    def test_existing_execution_cannot_switch_backend(self,ready):
        self.bridge.store.change(self.pid,lambda doc:doc.update(execution_context={'backend':'host_session'}))
        with patch('configured_production.request_design') as dispatch:
            with self.assertRaisesRegex(ValueError,'原项目已有'):self.start()
            dispatch.assert_not_called()

if __name__=='__main__':unittest.main()
