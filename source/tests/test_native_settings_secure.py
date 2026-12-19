import base64,json,tempfile,unittest
from pathlib import Path
from production_host_bridge import ProductionBridge,tools

def seal(session,values):
    from cryptography.hazmat.primitives import serialization,hashes
    from cryptography.hazmat.primitives.asymmetric import padding
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    import os
    key=AESGCM.generate_key(bit_length=256);iv=os.urandom(12)
    public=serialization.load_der_public_key(base64.b64decode(session['public_key']))
    fields=dict(key=public.encrypt(key,padding.OAEP(mgf=padding.MGF1(hashes.SHA256()),algorithm=hashes.SHA256(),label=None)),iv=iv,
        data=AESGCM(key).encrypt(iv,json.dumps(values).encode(),session['id'].encode()))
    return dict(id=session['id'],**{k:base64.b64encode(v).decode() for k,v in fields.items()})

class NativeSecureSettingsTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.bridge=ProductionBridge(self.root);self.addCleanup(self.bridge.close)
    def test_native_form_encrypts_keys_preserves_them_and_rejects_replay(self):
        from api_settings import load_api_settings
        before=self.bridge.plugin_settings_connection()
        packet=seal(before['credential_session'],{'OPENAI_API_KEY':'fixture-private-native-key'})
        result=self.bridge.plugin_settings_connection(action='save',revision=before['revision'],
            values={'IMAGE_ROBOT_BASE_URL':'https://api.openai.com/v1','OPENAI_IMAGE_MODEL':'gpt-image-1','OPENAI_TEXT_MODEL':'gpt-4.1-mini','IMAGE_ROBOT_ALLOW_RELAY':'0'},sealed_credentials=packet)
        self.assertTrue(result['image_key_saved'])
        for value in (packet,result,json.loads((self.root/'api-settings.json').read_text())):
            self.assertNotIn('fixture-private-native-key',json.dumps(value))
        self.assertEqual(load_api_settings(self.root/'api-settings.json')['OPENAI_API_KEY'],'fixture-private-native-key')
        with self.assertRaisesRegex(ValueError,'过期|已使用'):
            self.bridge.plugin_settings_connection(action='save',revision=result['revision'],values={},sealed_credentials=packet)
        saved=(self.root/'api-settings.json').read_bytes()
        with self.assertRaises(ValueError):self.bridge.plugin_settings_connection(action='save',revision=result['revision'],values={'OPENAI_API_KEY':'plaintext-forbidden'})
        self.assertEqual(saved,(self.root/'api-settings.json').read_bytes())
        self.bridge.plugin_settings_update({'api_image_model':'replacement','desktop_analysis_concurrency':4})
        self.assertEqual(load_api_settings(self.root/'api-settings.json')['OPENAI_API_KEY'],'fixture-private-native-key')
    def test_native_model_service_is_available_without_borrowing_image_keys(self):
        from model_service_settings import private_settings
        before=self.bridge.plugin_settings_connection(service='model')
        packet=seal(before['credential_session'],{'api_key':'fixture-separate-3d-key'})
        result=self.bridge.plugin_settings_connection(service='model',action='save',revision=before['revision'],
            values={'enabled':True,'texture_resolution':'8k'},sealed_credentials=packet)
        self.assertTrue(result['configured']);self.assertEqual(private_settings(self.root)['api_key'],'fixture-separate-3d-key')
        self.assertFalse((self.root/'api-settings.json').exists())
        self.bridge.plugin_settings_update({'model_geometry':'standard'})
        self.assertEqual(private_settings(self.root)['api_key'],'fixture-separate-3d-key')
    def test_invalid_batch_does_not_partially_change_other_controls(self):
        before=self.bridge.plugin_settings_read()['values']
        for update in ({'desktop_analysis_concurrency':6,'api_base':'file:///forbidden'}, {'desktop_analysis_concurrency':6,'model_texture':'512'}, {'api_relay':1}, {'desktop_analysis_concurrency':6,'api_image_model':'bad\nmodel'}):
            with self.assertRaises(ValueError):self.bridge.plugin_settings_update(update)
            self.assertEqual(self.bridge.plugin_settings_read()['values'],before)
    def test_host_settings_cover_all_features_and_exclude_aesthetic_navigation(self):
        result=self.bridge.plugin_settings_read();catalog={t['name']:t for t in tools(plugin_mode=True)}
        actions=[r['tool'] for g in result['layout'] for r in g['items'] if r['kind']=='tool']
        self.assertEqual(len(actions),len(set(actions)))
        self.assertEqual(set(actions),{'plugin_settings_open'})
        self.assertEqual(catalog['plugin_settings_connection']['_meta']['ui']['visibility'],['app'])
        self.assertNotIn('openai/ui',catalog['plugin_open'].get('_meta',{}))
        self.assertTrue({'api_image_model','api_assistant_protocol','model_geometry','model_texture','desktop_analysis_concurrency'}<=result['values'].keys())
