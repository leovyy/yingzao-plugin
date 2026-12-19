"""编辑器的模型连接发现。测试不读取用户代理，不触发真实网络。"""
from http.client import HTTPException
import os
import subprocess
import types
import unittest
from unittest.mock import MagicMock,patch

import local_http_proxy as route
from connected_text_model import Client
from errors import ProviderError


class ModelRoute(unittest.TestCase):
    def setUp(self):
        for func in (route._verified_loopback_proxy,route._local_clients):
            func.cache_clear()
            self.addCleanup(func.cache_clear)

    @unittest.skipUnless(os.name=='nt','仅 Windows 提供进程归属查询')
    def test_allowlist_output_and_cache(self):
        lines='127.0.0.1 3333\n127.0.0.1 3333\n::1 12345\n0.0.0.0 8623\n10.0.0.1 882\nbad\n127.0.0.1 0\n::1 65536\n::1 ２３\n127.0.0.1 -1'
        with patch.object(route.subprocess,'run',return_value=types.SimpleNamespace(stdout=lines)) as run:
            self.assertEqual(route._local_clients(1),(('127.0.0.1',3333),('::1',12345)))
            route._local_clients(1)
            self.assertEqual(run.call_count,1)
            command=run.call_args.args[0][-1]
            self.assertIn('SessionId',command)
            self.assertIn('OwningProcess',command)
            self.assertNotIn('CommandLine',command)
            self.assertEqual(run.call_args.kwargs.get('timeout'),6)
            run.side_effect=subprocess.TimeoutExpired('local',6)
            self.assertEqual(route._local_clients(2),())

    def test_bypass_means_no_discovery(self):
        for bypass in ('*','chatgpt.com'):
            with patch.object(route.urllib.request,'getproxies_environment',return_value={'no':bypass}), \
                 patch.object(route,'_local_clients') as find,patch.object(route,'candidate_proxy_endpoints') as configured:
                self.assertEqual(tuple(route._model_routes('chatgpt.com',10)),())
                find.assert_not_called()
                configured.assert_not_called()
        with patch.object(route.urllib.request,'getproxies_environment',return_value={}), \
             patch.object(route.urllib.request,'getproxies_registry',create=True,return_value={'https':'http://127.0.0.1:8080'}), \
             patch.object(route.urllib.request,'proxy_bypass_registry',create=True,return_value=True),patch.object(route,'_local_clients') as find:
            self.assertEqual(tuple(route._model_routes('chatgpt.com',12)),())
            find.assert_not_called()

    def test_tls_failure_skips_port(self):
        # 即使同名进程存在也必须具备完整 TLS 能力，只采纳回环地址。
        blocked,invalid,ok=MagicMock(),MagicMock(),MagicMock()
        blocked.connect.side_effect=HTTPException()
        invalid.connect.side_effect=OSError()
        with patch.object(route.urllib.request,'getproxies_environment',return_value={}), \
             patch.object(route.urllib.request,'getproxies_registry',create=True,return_value={}), \
             patch.object(route,'candidate_proxy_endpoints',return_value=(('8.8.8.8',555),('127.0.0.1',111))), \
             patch.object(route,'_local_clients',return_value=(('127.0.0.1',111),('127.0.0.1',222),('::1',333))), \
             patch.object(route.http.client,'HTTPSConnection',side_effect=[blocked,invalid,ok]) as client:
            self.assertEqual(route._verified_loopback_proxy('chatgpt.com',1),'http://[::1]:333')
            self.assertEqual(client.call_count,3)
            for obj in (blocked,invalid,ok):
                obj.set_tunnel.assert_called_once_with('chatgpt.com',443)
                obj.close.assert_called_once_with()

    def test_child_only(self):
        with patch.object(route,'_verified_loopback_proxy',return_value='http://127.0.0.1:3333') as test:
            for k in ('https','http','all'):
                with patch.object(route.urllib.request,'getproxies_environment',return_value={k:'http://proxy'}):
                    self.assertIsNone(route.reference_model_environment())
            test.assert_not_called()
            previous=os.environ.copy()
            with patch.object(route.urllib.request,'getproxies_environment',return_value={'no':'intranet.local'}):
                env=route.reference_model_environment()
            self.assertEqual(env['HTTPS_PROXY'],'http://127.0.0.1:3333')
            self.assertIn('intranet.local',env['NO_PROXY'])
            self.assertIn('127.0.0.1',env['NO_PROXY'])
            self.assertEqual(os.environ.copy(),previous)

    def test_provider_without_native_image(self):
        # 有视觉输入不等于可以生图。在领取票据前验证当前服务，不改用其他后端。
        c=Client.__new__(Client)
        c.studio_image=True
        c.reference_analysis=False
        c.rpc=MagicMock(side_effect=[{'account':{'type':'chatgpt'}},{'imageGeneration':False}])
        with self.assertRaises(ProviderError) as err:c.models()
        self.assertEqual(err.exception.outcome,'not_sent')
        self.assertEqual(c.rpc.call_args.args[0],'modelProvider/capabilities/read')

    def test_routing_failure_only_before_submit(self):
        from connected_text_model import WorkspaceRoutingTimeout,rpc_failure
        message=dict(message='workspace routing discovery timed out')
        for op,sent,eligible in (('account/read',False,True),('account/read',True,False),
                                 ('turn/start',False,False),('model/list',False,False)):
            err=rpc_failure(op,message,sent)
            self.assertEqual(isinstance(err,WorkspaceRoutingTimeout),eligible)
            self.assertEqual(err.code,'codex_rpc_rejected')
        for why in ('unauthorized','permission denied','network down'):
            self.assertNotIsInstance(rpc_failure('account/read',{'message':why},False),WorkspaceRoutingTimeout)

    def test_route_rebuild_limited_to_preflight(self):
        import studio_director as sd
        from connected_text_model import rpc_failure
        # 只允许重建一次。图像会话和看图会话都不能在权限失败、账号失效或已发送后再次调用。
        for image in (False,True):
            for msg,sent,attempts in (('workspace routing discovery timed out',False,2),
                                      ('workspace routing discovery timed out',True,1),
                                      ('unauthorized',False,1),('permission denied',False,1)):
                c=MagicMock()
                c.sent=sent;c.config={}
                c.models.side_effect=rpc_failure('account/read',{'message':msg},sent)
                with patch('connected_text_model.Client',return_value=c) as connect,patch.object(route,'refresh_model_routes') as refresh:
                    with self.assertRaises(ProviderError):sd._connect_studio('demo',image=image,progress=MagicMock())
                    self.assertEqual(connect.call_count,attempts)
                    self.assertEqual(refresh.call_count,attempts-1)
                    self.assertEqual(c.close.call_count,attempts)
                    c.generate.assert_not_called()

    def test_reconnect_never_switches_provider_or_required_model(self):
        import studio_director as sd
        from connected_text_model import rpc_failure
        for provider,models in [('other',['a']),(None,['b'])]:
            a,b=MagicMock(),MagicMock()
            a.config={};a.sent=False
            a.models.side_effect=rpc_failure('account/read',{'message':'workspace routing discovery timed out'},False)
            b.config={'model_provider':provider}
            b.models.return_value=dict(default_model='b',vision_models=models)
            with patch('connected_text_model.Client',side_effect=[a,b]),patch.object(route,'refresh_model_routes'):
                with self.assertRaises(ValueError):
                    sd._connect_studio('demo',image=True,required='a',progress=MagicMock())
            a.close.assert_called_once()
            b.close.assert_called_once()
            b.generate.assert_not_called()
