from code_assets import code_asset
"""Production adapter for an explicitly selected articulated rock-golem recipe."""
import hashlib
import json
import time
from pathlib import Path


def run(runner,pid,aids,*,visible=True,force=False):
    from model_workflow import approved,current_model,signature
    from qijimu_bmd import sha
    from qijimu_blender import author
    from open_source_tools import load,executable
    from builtin_mcp import find_software
    store=runner.store
    for aid in aids:
        if not runner.guard(pid):return
        project=store.get(pid);asset=store.asset(project,aid)
        if current_model(project,asset) and not force:continue
        if not approved(project,asset):raise ValueError('当前设计版本尚未确认。')
        version=next(v for v in asset['versions'] if v['id']==asset['current_version'])
        if sha(store.file(pid,version['file']))!=asset['model_approval']['sha256']:
            raise ValueError('设计原文件指纹已变化。')
        key=hashlib.sha256((version['sha256']+''.join(sha(code_asset(n)) for n in
            ('qijimu_bmd.py','qijimu_blender.py','qijimu_blender_script.py','qijimu_blender_ui.py'))).encode()).hexdigest()[:24]
        folder=store.directory(pid)/'models'/aid/key
        if visible and not (folder/'blender-receipt.json').is_file():
            from blender_live_session import ensure_available
            ensure_available(store.directory(pid))
        rid=store.start(pid,'modeling',aid,input_revision=project['input_revision'],asset_revision=asset['revision'])
        try:
            runner.notify(pid,'Blender 制作岩甲网格、UV、15根骨骼及11套动作，并导出原生BMD；不是通用图生3D。')
            config=load(store.root.parent)['blender']
            program=executable(config['executable'] or find_software().get('blender',''),'Blender')
            def progress(message):
                def save(doc):
                    step=next(r for r in doc['runs'] if r['id']==rid)
                    step['local_progress']={'stage':message,'at':time.time(),'source':'Blender authoring timer'}
                    store.event(doc,message)
                store.change(pid,save);runner.notify(pid,message)
            receipt=author(folder,store.file(pid,version['file']),program,max(900,config['timeout']),
                           live=visible,on_stage=progress,workspace=store.directory(pid))
            paths={key:str((folder/name).relative_to(store.directory(pid))).replace('\\','/') for key,name in
                [('bmd','MoltenRidge.bmd'),('rock','yz_golem_rock.ozt'),('core','yz_golem_core.ozt'),
                 ('blend','MoltenRidge.blend'),('glb','MoltenRidge.glb'),('preview','blender-preview.png'),
                 ('manifest','blender-receipt.json'),('validation','blender-validation.json'),
                 ('walk','walk.webp'),('attack','attack.webp'),('idle','idle.webp'),('death','death.webp')]}
            model=dict(paths,backend='qijimu_rock_golem',files=[k for k in paths if k!='preview'],
                source_version=version['id'],signature=signature(asset),input_revision=project['input_revision'],at=time.time(),
                notes=['Blender 岩甲魔像专用建模配方，不是设计图自动重建。','未制作法线贴图；平面法线和显式UV已写入BMD。',
                       'Blender 预览不是游戏截图；游戏运行时、伤害与调试生成需另验。'],
                sha256={k:sha(store.file(pid,v)) for k,v in paths.items()})
            # Immutable local output is recoverable if the final transaction fails.
            proof=store.file(pid,'tool-receipts/'+rid+'.json');proof.parent.mkdir(parents=True,exist_ok=True)
            proof.write_text(json.dumps(model,ensure_ascii=False),encoding='utf-8')
            store.finish(pid,rid,extra={'model':model},delivery_output={'kind':'model3d','output':model})
        except Exception as exc:
            runner._failure(pid,rid,exc);raise
    store.change(pid,lambda doc:doc.update(phase='review'))
