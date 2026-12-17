from code_assets import code_asset
"""Local Blender authoring stage for the explicit QiJiMU rock-golem recipe."""
import json
from pathlib import Path
import subprocess

from qijimu_bmd import Golem, ACTIONS, KEYS, build, sha


def author(folder,reference,executable,timeout=900,live=False,on_stage=None,workspace=None):
    from PIL import Image
    folder=Path(folder);reference=Path(reference)
    workspace=Path(workspace) if workspace else folder.parents[2]
    script=code_asset('qijimu_blender_script.py')
    folder.mkdir(parents=True,exist_ok=True)
    receipt=folder/'blender-receipt.json'
    identity=dict(reference_sha256=sha(reference),script_sha256=sha(script),
                  ui_sha256=sha(code_asset('qijimu_blender_ui.py',consumer='blender')),
                  geometry_sha256=sha(code_asset('qijimu_bmd.py',consumer='blender')))
    if receipt.exists():
        saved=json.loads(receipt.read_text(encoding='utf-8'))
        if saved['identity']!=identity:raise ValueError('Blender candidate belongs to another input')
        for name,digest in saved['files'].items():
            if sha(folder/name)!=digest:raise ValueError('Blender candidate file changed: '+name)
        return saved
    if (folder/'request.json').exists():
        raise ValueError('Previous local Blender attempt has no complete receipt; inspect files before retry')
    from blender_live_session import ensure_available,launch
    if live:ensure_available(workspace)
    base=folder/'geometry';build(base,identity['reference_sha256'])
    Image.open(base/'rock.png').save(folder/'rock.png',optimize=True)
    # Core preview texture is the same RGBA bytes as the native OZT output.
    raw=(base/'yz_golem_core.ozt').read_bytes()
    import numpy as np
    core=np.frombuffer(raw[22:],dtype='uint8').reshape(512,512,4)[::-1,:,[2,1,0,3]]
    Image.fromarray(core).save(folder/'core.png',optimize=True)
    for n in ('yz_golem_rock.ozt','yz_golem_core.ozt'):(folder/n).write_bytes((base/n).read_bytes())
    g=Golem()
    job=dict(bones=[dict(name=b['name'],parent=b['parent'],pos=b['pos'].tolist()) for b in g.bones],
             meshes=[[[bi,p.tolist(),n.tolist(),uv.tolist()] for bi,p,n,uv in tris] for tris in g.meshes],
             actions=ACTIONS,keys=KEYS,reference=str(reference.resolve()),
             poses=[[[[p.tolist() for p in pos],rot.tolist()] for pos,rot in [g.pose(a,k) for k in range(KEYS)]] for a in range(len(ACTIONS))])
    request=folder/'request.json';request.write_text(json.dumps(job),encoding='utf-8')
    command=[str(executable)]+([] if live else ['--background'])+['--factory-startup','--python',str(script),'--',str(request)]+(['--live'] if live else [])
    import time
    started=time.monotonic();seen=0
    with (folder/'blender.log').open('wb') as log:
        process=launch(command,workspace,folder,visible=live,stdout=log,scene_file=str(folder/'MoltenRidge.blend'))
        while True:
            if live and 'EXCEPTION_ACCESS_VIOLATION' in (folder/'blender.log').read_text(encoding='utf-8',errors='replace'):
                raise RuntimeError('Blender native crash; crash dialog/process retained, no automatic retry')
            state=folder/'live-state.json'
            if live and state.exists():
                value=json.loads(state.read_text(encoding='utf-8'))
                for event in value['events'][seen:]:
                    if on_stage:on_stage(event['message'])
                seen=len(value['events'])
                if value['done']:break
                if value['stage'].startswith('制作失败'):raise RuntimeError(value['stage'])
            code=process.poll()
            if code is not None:
                if code:raise RuntimeError('Blender authoring failed; inspect '+str(folder/'blender.log'))
                break
            if time.monotonic()-started>timeout:
                raise TimeoutError('Local Blender still has no complete receipt; inspect original process, do not duplicate')
            time.sleep(.2)
    proof=json.loads((folder/'blender-validation.json').read_text(encoding='utf-8'))
    if proof['max_error_game_units']>.002 or proof['actions']!=ACTIONS:raise ValueError('Blender/BMD action verification failed')
    for action in ('idle','walk','attack','death'):
        frames=[]
        for p in sorted((folder/('frames-'+action)).glob('*.png')):
            with Image.open(p) as im:frames.append(im.convert('RGB'))
        if len(frames)!=13:raise ValueError('Incomplete Blender animation preview')
        frames[0].save(folder/(action+'.webp'),save_all=True,append_images=frames[1:],duration=83,loop=0,lossless=True,method=2)
        for im in frames:im.close()
    files=['MoltenRidge.blend','MoltenRidge.glb','MoltenRidge.bmd','yz_golem_rock.ozt','yz_golem_core.ozt',
           'rock.png','core.png','blender-preview.png','idle.webp','walk.webp','attack.webp','death.webp','blender-validation.json']
    saved=dict(identity=identity,proof=proof,files={n:sha(folder/n) for n in files},
               notes=['Authored articulated rock creature; not image-to-mesh reconstruction.',
                      'Native BMD exported from Blender mesh, UVs, rigid weights and evaluated poses.',
                      'Flat normals; no baked normal map. GameScene acceptance remains separate.'])
    receipt.write_text(json.dumps(saved,ensure_ascii=False,indent=2),encoding='utf-8')
    return saved
