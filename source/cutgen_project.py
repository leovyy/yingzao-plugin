"""Import exact cutgen candidates as versions in an existing owned project.

One physical image maps to one project asset. Imports never accept, dispatch,
resize, overwrite historical files, or hide unresolved cutgen requirements.
"""
import copy,hashlib,json,sqlite3,time,uuid
from contextlib import closing
from pathlib import Path
from PIL import Image
from collaboration_actions import session
from open_source_jobs import sha
from open_source_tools import digest


def bind(bridge,run_id,session_id,bindings,expected_revision):
    if type(expected_revision) is not int or expected_revision<0:raise ValueError('请提供已核对的切图会话版本。')
    if not isinstance(bindings,list) or not 1<=len(bindings)<=256:raise ValueError('一次关联1～256件物理素材。')
    fields={'slice_id','asset_id','expected_asset_revision'}
    if any(not isinstance(x,dict) or set(x)!=fields or type(x['expected_asset_revision']) is not int or x['expected_asset_revision']<1 for x in bindings):raise ValueError('每件需要slice_id、asset_id及expected_asset_revision。')
    if len({x['slice_id'] for x in bindings})!=len(bindings) or len({x['asset_id'] for x in bindings})!=len(bindings):raise ValueError('每件物理切图只能对应一个独立素材条目；多个物理图请先显式补齐清单。')
    cut=session(bridge,session_id)
    # Retrying exactly the same input reuses its receipt, even after later edits.
    request_key=digest(dict(run_id=run_id,session_id=session_id,bindings=bindings,expected_revision=expected_revision))
    def apply(pid):
        project=bridge.store.get(pid)
        previous=next((r for r in project.get('cutgen_imports',[]) if r['request_key']==request_key),None)
        if previous:return dict(project_id=pid,run_id=run_id,session_id=session_id,bindings=copy.deepcopy(previous['bindings']),idempotent=True,accepted=False,model_calls=0)
        with closing(sqlite3.connect(cut.db,timeout=15)) as cutdb,cutdb:
            cutdb.execute('BEGIN IMMEDIATE')
            doc=json.loads(cutdb.execute('SELECT document FROM session WHERE id=1').fetchone()[0])
            if doc['revision']!=expected_revision:raise ValueError('切图会话已更新，请刷新后重新核对关联。')
            cut.check_source();rows={r['id']:r for r in doc['regions']};prepared=[];total=0
            if not project.get('pause_requested'):raise ValueError('先暂停原项目并核对未完成作业，再关联素材；不会自行启动原运行。')
            for item in bindings:
                row=rows.get(item['slice_id'])
                if not row or not row.get('output'):raise ValueError('切图候选不存在或尚未生成。')
                asset=bridge.store.asset(project,item['asset_id'])
                if asset['locked']:raise ValueError('已确认锁定的素材不会被切图关联覆盖。')
                if asset['revision']!=item['expected_asset_revision']:raise ValueError('项目素材已改变，请重新核对版本。')
                output=row['output'];source=(cut.folder/output['file']).resolve(strict=True)
                if not source.is_relative_to(cut.folder) or source.stat().st_size>24*1024*1024:raise ValueError('切图文件不在原会话中或超过24MiB。')
                raw=source.read_bytes();fingerprint=hashlib.sha256(raw).hexdigest();total+=len(raw)
                if total>64*1024*1024:raise ValueError('本批候选超过64MiB，请分批关联。')
                if fingerprint!=output['sha256']:raise ValueError('切图候选文件已改变，未导入。')
                with Image.open(source) as image:
                    image.load();rgba=image.convert('RGBA');size=list(rgba.size);alpha=rgba.getchannel('A').getextrema()
                    if size!=output['size'] or hashlib.sha256(rgba.tobytes()).hexdigest()!=output['rgba_sha256']:raise ValueError('切图尺寸或原生像素指纹不符。')
                bound=dict(session_id=session_id,source_sha256=doc['source_sha256'],source_pixels_sha256=doc['source_pixels_sha256'],session_revision=expected_revision,
                    slice_id=row['id'],source_box=row['box'],target_rect=row['target_rect'],nine_slice=row['nine_slice'],output_sha256=fingerprint,
                    output_state=output['state'],method=output['method'],requirements=copy.deepcopy(row.get('requirements',{})),provenance=copy.deepcopy(output.get('provenance')),
                    protected_pixel_check=copy.deepcopy(output.get('protected_pixel_check')))
                key=digest(bound);relative='assets/'+asset['id']+'/cutgen-'+key+'.png';target=bridge.store.file(pid,relative);target.parent.mkdir(parents=True,exist_ok=True)
                if target.exists():
                    if sha(target)!=fingerprint:raise ValueError('原有不可变导入文件指纹不符。')
                else:
                    temporary=target.with_name(uuid.uuid4().hex+'.tmp');temporary.write_bytes(raw);temporary.replace(target)
                from production_engine import thumbnail
                issues=[]
                if output['state']!='ready':issues.append('切图仍需透明分层、局部补图或检查，不能接受为成品。')
                delivery=asset.get('delivery_size',asset['size'])
                if delivery!='auto' and size!=list(map(int,delivery.split('x'))):issues.append('原生尺寸与项目要求不同，未缩放。')
                if asset['transparent'] and alpha[0]==255:issues.append('项目要求透明底，本件尚无真实透明像素。')
                source_design=None
                design=next((v for v in project.get('design_versions',[]) if v['id']==project.get('design_version')),None)
                if design:
                    design_path=bridge.store.file(pid,design['file'])
                    if sha(design_path)==design.get('sha256'):
                        with Image.open(design_path) as image:
                            if list(image.size)==doc['source_size'] and hashlib.sha256(image.convert('RGBA').tobytes()).hexdigest()==doc['source_pixels_sha256']:source_design=design['id']
                    if not source_design:issues.append('切图原图与当前项目设计尚未证明同源，未绑定该设计版本。')
                version=dict(id=uuid.uuid4().hex,file=relative,thumbnail=thumbnail(bridge.store,pid,relative),sha256=fingerprint,pixel_size=size,source='cutgen_import',processed=False,demo=False,stale=False,
                    at=time.time(),issues=issues,design_version_id=source_design,cutgen_binding=bound,cutgen_binding_sha256=key)
                prepared.append((item,version))
            def commit(current):
                if current['input_revision']!=project['input_revision'] or not current.get('pause_requested'):raise ValueError('项目需求或暂停状态已改变，整批未发布。')
                if any(r['status']=='running' or r['status']=='uncertain' and not r.get('resolved') for r in current['runs']):raise ValueError('项目出现未完成步骤，整批未发布。')
                for item,version in prepared:
                    asset=bridge.store.asset(current,item['asset_id'])
                    if asset['locked'] or asset['revision']!=item['expected_asset_revision']:raise ValueError('素材刚刚更新，整批未发布。')
                receipt=[]
                for item,version in prepared:
                    asset=bridge.store.asset(current,item['asset_id']);asset['versions'].append(version)
                    asset.update(current_version=version['id'],revision=asset['revision']+1,state='issue' if version['issues'] else 'review')
                    # Any old acceptance belongs to the retained old version.
                    asset.pop('human_approval',None);asset.pop('human_animation_approval',None);asset.pop('deviation_acceptance',None)
                    receipt.append(dict(slice_id=item['slice_id'],asset_id=asset['id'],version_id=version['id'],sha256=version['sha256'],state=asset['state']))
                current.setdefault('cutgen_imports',[]).append(dict(request_key=request_key,run_id=run_id,session_id=session_id,bindings=receipt,at=time.time()))
                bridge.store.event(current,'切图候选已关联原项目，共'+str(len(receipt))+'件；原版本保留，未自动确认或调用模型。')
            published=bridge.store.change(pid,commit)
        receipt=next(r for r in published['cutgen_imports'] if r['request_key']==request_key)
        return dict(project_id=pid,run_id=run_id,session_id=session_id,bindings=copy.deepcopy(receipt['bindings']),accepted=False,model_calls=0,idempotent=False)
    return bridge._edit_project(run_id,apply)
