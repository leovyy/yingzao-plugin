"""Native single-texture contract and exact runtime-format round trips."""
import json,tempfile,unittest
from pathlib import Path
from PIL import Image,ImageDraw
from qijimu_skill_vfx import SOURCE_FILES,contract,encode_bmd,decode_bmd,package,inspect,sha,runtime_evidence


class QiJiMuSkillVfxTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
        self.workspace=self.root/'game';self.workspace.mkdir()
        source_text=['QYSKFX01 SkillVisualBmd(string Texture, float Radius, float Height, float Brightness)',
            'new Vector2(0, 0) new Vector2(1, 1) _skill != 41 DrawUserPrimitives',
            'void TickWheel() lane < 5 SetLight(lane Emit( await LoadWheelVisual(); DrawWheelVisual();']
        for name,text in zip(SOURCE_FILES,source_text):
            path=self.workspace/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_text(text,'utf-8')
        self.source=self.root/'texture.png';image=Image.new('RGB',(256,256));ImageDraw.Draw(image).arc((30,30,225,225),20,230,fill=(60,150,255),width=8);image.save(self.source)
    def make(self):return package(self.source,self.root/'out',self.workspace,source_sha256=sha(self.source))
    def test_single_texture_exact_roundtrip_is_candidate_not_game_acceptance(self):
        folder=self.make();result=inspect(folder,workspace=self.workspace)
        self.assertTrue(result['pixel_roundtrip']);self.assertFalse(result['engine_acceptance'])
        m=json.loads((folder/'manifest.json').read_text('utf-8'))
        self.assertFalse(m['installed']);self.assertFalse(m['runtime']['sprite_animation_consumed'])
        self.assertEqual((folder/'source.png').read_bytes(),self.source.read_bytes())
        self.assertEqual(len(m['runtime']['source_sha256']),3)
        self.assertEqual(result['adapter_status'],'adapter_source_verified');self.assertFalse(result['ready_for_game'])
    def test_unknown_input_and_sprite_contract_are_rejected(self):
        with self.assertRaisesRegex(ValueError,'指纹变化'):package(self.source,self.root/'out',self.workspace,source_sha256='0'*64)
        with self.assertRaisesRegex(ValueError,'单张运行时纹理'):package(self.source,self.root/'out',self.workspace,source_sha256=sha(self.source),source_kind='sprite_atlas')
        with self.assertRaises(ValueError):contract(dict(frames=24))
    def test_transparency_and_unclosed_edges_are_not_silently_cutout(self):
        image=Image.open(self.source).convert('RGBA');image.putpixel((0,0),(40,50,60,0));image.save(self.source)
        with self.assertRaisesRegex(ValueError,'全不透明'):self.make()
        image.putpixel((0,0),(40,50,60,255));image.save(self.source)
        with self.assertRaisesRegex(ValueError,'边缘'):self.make()
    def test_bmd_bounds_truncation_and_traversal_are_rejected(self):
        c=contract();self.assertEqual(decode_bmd(encode_bmd(c))['texture'],c['texture'])
        for invalid in (dict(radius=401),dict(brightness=0),dict(height=float('nan')),dict(texture='Effect/../x.tga')):
            with self.assertRaises(ValueError):contract(invalid)
        with self.assertRaises(ValueError):decode_bmd(encode_bmd(c)[:-1])
    def test_package_is_immutable_and_consumer_change_invalidates_binding(self):
        first=self.make();second=self.make();self.assertNotEqual(first,second)
        path=self.workspace/SOURCE_FILES[1];path.write_text(path.read_text('utf-8')+' // revised','utf-8')
        with self.assertRaisesRegex(ValueError,'源码已变化'):inspect(first,workspace=self.workspace)
        texture=first/'Effect/yingzao_twisting_slash.ozt';data=texture.read_bytes();texture.write_bytes(data[:-1]+b'X')
        with self.assertRaisesRegex(ValueError,'指纹变化'):inspect(first)
    def test_missing_adapter_still_packages_honest_offline_candidate_without_game_write(self):
        for name in SOURCE_FILES[:2]:(self.workspace/name).unlink()
        path=self.workspace/SOURCE_FILES[2];path.write_text('void TickWheel() lane < 5 SetLight(lane Emit(','utf-8')
        before={str(p.relative_to(self.workspace)):p.read_bytes() for p in self.workspace.rglob('*') if p.is_file()}
        folder=self.make();result=inspect(folder,workspace=self.workspace)
        self.assertEqual(result['adapter_status'],'adapter_unavailable');self.assertFalse(result['ready_for_game'])
        m=json.loads((folder/'manifest.json').read_text('utf-8'))
        self.assertTrue(m['runtime']['native_composition_source_verified'])
        self.assertEqual(m['format_status'],'proposed_consumer_contract_not_installable')
        self.assertFalse(m['preview']['runtime_consumed'])
        after={str(p.relative_to(self.workspace)):p.read_bytes() for p in self.workspace.rglob('*') if p.is_file()}
        self.assertEqual(before,after)
        with self.assertRaisesRegex(ValueError,'游戏工程外'):package(self.source,self.workspace/'Data',self.workspace,source_sha256=sha(self.source))
    def test_absent_workspace_or_missing_hooks_never_claims_adapter_ready(self):
        self.assertEqual(runtime_evidence()['adapter_status'],'adapter_unavailable')
        folder=package(self.source,self.root/'no-game',source_sha256=sha(self.source))
        self.assertEqual(inspect(folder)['adapter_status'],'adapter_unavailable')
        path=self.workspace/SOURCE_FILES[2];path.write_text('void TickWheel() lane < 5 SetLight(lane Emit(','utf-8')
        self.assertEqual(runtime_evidence(self.workspace)['adapter_status'],'adapter_unavailable')
    def test_manifest_cannot_claim_game_ready_or_sprite_consumption(self):
        folder=self.make();path=folder/'manifest.json';m=json.loads(path.read_text('utf-8'));m['ready_for_game']=True;path.write_text(json.dumps(m),'utf-8')
        with self.assertRaisesRegex(ValueError,'离线候选'):inspect(folder)
        m['ready_for_game']=False;m['runtime']['sprite_animation_consumed']=True;path.write_text(json.dumps(m),'utf-8')
        with self.assertRaisesRegex(ValueError,'能力声明'):inspect(folder)
    def test_catalog_lists_manual_candidate_without_automatic_runtime_adapter(self):
        from work_library import catalog,compile_plan
        template=next(t for t in catalog()['templates'] if t['id']=='qijimu-wheel-v1')
        self.assertFalse(template['automatic_dag_adapter']);self.assertFalse(template['game_write_allowed'])
        self.assertFalse(template['ready_for_game']);self.assertEqual(template['adapter_status'],'not_inspected')
        self.assertEqual(template['delivery_scope'],'standalone_offline_candidate')
        with self.assertRaisesRegex(ValueError,'尚无自动适配器'):compile_plan(dict(nodes=[dict(id='native',unit='qijimu-wheel-v1')]),'a'*32)


if __name__=='__main__':unittest.main()
