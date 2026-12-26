import argparse,pathlib,subprocess,sys
root=pathlib.Path(__file__).resolve().parent.parent
modules=['test_genesis_studio','test_compression_pipeline','test_workflow_composition','test_title_theme_motion','test_creative_quality','test_creative_research','test_mozhou_integration','test_native_settings_views','test_model_texture','test_library_preferences','test_host_routing_policy','test_reference_reanalysis','test_reference_recognition_v2','test_host_image_prompt','test_feed_migration','test_external_recovery','test_plugin_ui_lifetime','test_reference_grounding','test_agent_request','test_feed_integrity','test_settings_consolidation','test_model_workflow','test_model_delivery_files','test_blender_command_queue','test_blender_recovery','test_blender_live_session','test_native_action_update','test_rework_state','test_layout_first','test_remote_model_service','test_production_benchmark','test_unified_contracts','test_plugin_only', 'test_api_plugin', 'test_plugin_settings', 'test_plugin_aesthetics', 'test_plugin_memory', 'test_local_library', 'test_desktop_settings', 'test_plugin_desktop_feed', 'test_automatic_reference_analysis', 'test_native_plugin_host', 'test_design_self_review', 'test_production_guidance', 'test_path_identity', 'test_plugin_bootstrap', 'test_reference_extraction', 'test_agent_design_review', 'test_configured_mcp', 'test_layout_first_workflow', 'test_api_plugin_review', 'test_api_plugin_review_v2', 'test_plugin_artifacts', 'test_plugin_distribution', 'test_aesthetic_library', 'test_aesthetic_review', 'test_aesthetic_direction']
# 覆盖工作台渐变蒙版、保护区与保留明暗调色。
# 独立图层、区域回图与本地视觉方案回归。
modules.insert(0,'test_studio_layers')
# 原图关系分析、局部观察坐标与双区保护。
modules.insert(0,'test_studio_scene')
# 受管任务首屏与回图导入共用创世纪视图。
modules.insert(0,'test_unified_studio')
modules.insert(0,'test_studio_selection')
# 交付路径与压缩算法分别覆盖，防止只通过编码测试却无法下载原图。
modules[:0]=['test_studio_lossless','test_studio_delivery']
# 网络发现采用模拟监听和 TLS 响应，回归无须外部账号。
modules.insert(0,'test_studio_connection')
modules.insert(0,'test_studio_color')
modules.insert(0,'test_process_lifetime_stdin')
modules.insert(0,'test_native_settings_secure')
modules.insert(0,'test_plugin_protocol_fallback')
modules.insert(0,'test_original_material_transfer')
modules.insert(0,'test_title_generated_motion')
modules.insert(0,'test_title_generated_layer_motion')
modules.insert(0,'test_title_apng')
modules.insert(0,'test_title_landmark_motion')
modules.insert(0,'test_title_keyframe_layer_composition')
modules.insert(0,'test_workbench_status_payload')
modules.insert(0,'test_title_atlas')
modules.insert(0,'test_title_scene_delivery')
modules.insert(0,'test_title_anatomical_mesh')
modules.insert(0,'test_host_image_capture')
modules.insert(0,'test_game_feature_poster')
runner='''import gc,sys,unittest,tempfile,pathlib
import webbrowser
# Unit regressions must never open a user's browser with an ephemeral URL.
webbrowser.open=lambda *args,**kwargs: False
# Windows hosted runners expose TEMP through an 8.3 alias; use one canonical
# fixture root so string expectations reflect the same files as production.
tempfile.tempdir=str(pathlib.Path(tempfile.gettempdir()).resolve())
class MainThreadSuite(unittest.TestSuite):
    def run(self,result,debug=False):
        try:return super().run(result,debug)
        finally:gc.collect()
loader=unittest.TestLoader();loader.suiteClass=MainThreadSuite
result=unittest.TextTestRunner(verbosity=2).run(loader.loadTestsFromNames(sys.argv[1:]))
sys.exit(not result.wasSuccessful())
'''
parser=argparse.ArgumentParser()
parser.add_argument('--module',action='append',help='Run a selected test module; repeat for related checks.')
args=parser.parse_args()
if args.module:
    if any(not n.startswith('test_') or not n.replace('_','').isalnum() for n in args.module):parser.error('Invalid test module')
    modules=args.module
raise SystemExit(subprocess.run([sys.executable,'-X','utf8','-c',runner,*['tests.'+n for n in modules]],cwd=root/'source').returncode)
