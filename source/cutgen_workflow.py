"""Persistent, source-bound cut/generate collaboration. Never calls a model itself."""
import copy
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import time
import uuid
from contextlib import contextmanager
from PIL import Image,ImageChops,ImageDraw,ImageOps
from open_source_jobs import sha,write
from open_source_tools import digest

REASONS={'occluded':'被其他元素遮挡','baked_text':'文字或数字已烘焙','missing_state':'缺少控件状态',
         'hidden_layer':'缺少隐藏图层','unknown_alpha':'无法证明透明边缘','shape_mismatch':'轮廓不符'}


def pixels(image):return hashlib.sha256(image.convert('RGBA').tobytes()).hexdigest()


def difference(expected,actual,mask=None):
    if expected.size!=actual.size:raise ValueError('对照尺寸不同，未缩放。')
    import numpy as np
    a=np.asarray(expected.convert('RGBA'),dtype=np.int16);b=np.asarray(actual.convert('RGBA'),dtype=np.int16)
    delta=np.abs(a-b);selected=np.ones(a.shape[:2],dtype=bool) if mask is None else np.asarray(mask.convert('L'))>0
    if not selected.any():raise ValueError('没有实际参与对照的像素。')
    changed=(delta.max(axis=2)>0)&selected
    return dict(compared_pixels=int(selected.sum()),different_pixels=int(changed.sum()),
                max_channel_delta=int(delta[selected].max()),mean_channel_delta=float(delta[selected].mean()),
                pixel_exact=not bool(changed.any()))


def route(image,row):
    reasons=[key for key in REASONS if key!='unknown_alpha' and row.get(key) is True]
    if reasons:return 'needs_generation',reasons
    if row.get('mask_png') or row.get('mask_file'):return 'estimated_mask',[]
    crop=image.crop(row['box']).convert('RGBA')
    if crop.getchannel('A').getextrema()[0]<255:return 'native_alpha',[]
    if row.get('unknown_alpha'):return 'needs_mask',[]
    return ('direct_crop' if row.get('opaque_rect') is True else 'crop_candidate'),[]


class CutgenSession:
    """Short transactions prevent two windows from silently replacing edits."""
    def __init__(self,folder,source=None):
        self.folder=Path(folder).resolve();self.folder.mkdir(parents=True,exist_ok=True)
        import threading
        self._edit_local=threading.local()
        self.db=self.folder/'session.sqlite3'
        with self.connection() as db:
            db.execute('CREATE TABLE IF NOT EXISTS session (id INTEGER PRIMARY KEY,revision INTEGER NOT NULL,document TEXT NOT NULL)')
            from cutgen_history import initialize
            initialize(db)
            db.execute('BEGIN IMMEDIATE')
            old=db.execute('SELECT document FROM session WHERE id=1').fetchone()
            if old is None:
                if source is None:raise ValueError('首次切图需要原始设计图。')
                source=Path(source).resolve(strict=True)
                if source.stat().st_size>40*1024*1024:raise ValueError('设计图超过40MiB。')
                raw=source.read_bytes()
                with Image.open(io.BytesIO(raw)) as im:
                    im.load()
                    if getattr(im,'n_frames',1)!=1 or im.width*im.height>40_000_000:raise ValueError('需要单帧设计图。')
                    image=ImageOps.exif_transpose(im).convert('RGBA');original_alpha='A' in im.getbands();original_mode=im.mode
                (self.folder/'source.original').write_bytes(raw);image.save(self.folder/'source.png')
                doc=dict(schema=1,id=uuid.uuid4().hex,revision=0,source_sha256=hashlib.sha256(raw).hexdigest(),
                         source_pixels_sha256=pixels(image),source_size=list(image.size),original_alpha=original_alpha,
                         original_mode=original_mode,regions=[],history=[],created_at=time.time())
                db.execute('INSERT INTO session VALUES (1,0,?)',(json.dumps(doc,ensure_ascii=False),))
            elif source and sha(Path(source))!=json.loads(old[0])['source_sha256']:
                raise ValueError('原设计图已改变；请建立新版本，不覆盖旧切图会话。')
        self.check_source()
    @contextmanager
    def connection(self):
        active=getattr(self._edit_local,'db',None)
        if active is not None:
            yield active
            return
        db=sqlite3.connect(self.db,timeout=15);db.execute('PRAGMA busy_timeout=15000')
        try:
            with db:yield db
        finally:db.close()
    def read(self):
        with self.connection() as db:return json.loads(db.execute('SELECT document FROM session WHERE id=1').fetchone()[0])
    def change(self,revision,callback):
        with self.connection() as db:
            grouped=getattr(self._edit_local,'db',None) is not None
            if not db.in_transaction:db.execute('BEGIN IMMEDIATE')
            r,raw=db.execute('SELECT revision,document FROM session WHERE id=1').fetchone()
            if r!=revision:raise ValueError('切图会话已在另一窗口更新，请刷新后继续。')
            doc=json.loads(raw);before=copy.deepcopy(doc);callback(doc);doc.update(revision=r+1,updated_at=time.time())
            if not grouped:
                from cutgen_history import record
                record(db,before,doc,'素材内容更新')
            db.execute('UPDATE session SET revision=?,document=? WHERE id=1',(r+1,json.dumps(doc,ensure_ascii=False)))
            return doc
    def edit_scope(self,label,expected_revision=None):
        from cutgen_history import group
        return group(self,label,expected_revision)
    def history_status(self):
        from cutgen_history import status
        return status(self)
    def restore_history(self,expected_revision,redo=False):
        from cutgen_history import restore
        return restore(self,expected_revision,redo)
    def check_source(self):
        doc=self.read()
        if sha(self.folder/'source.original')!=doc['source_sha256']:raise ValueError('保存的设计原返指纹变化。')
        with Image.open(self.folder/'source.png') as im:
            if pixels(im)!=doc['source_pixels_sha256'] or list(im.size)!=doc['source_size']:raise ValueError('切图基准像素已被修改。')
        return doc
    def set_regions(self,rows):
        from design_slicer import region
        doc=self.check_source();previous={r['id']:r for r in doc['regions']};checked=[];names=set();ids=set()
        if not isinstance(rows,list) or not 0<=len(rows)<=300:raise ValueError('每套最多300件明确素材。')
        for i,item in enumerate(rows):
            r=region(item['name'],item['box'],doc['source_size'])
            if any(type(x) is not int for x in item['box']):raise ValueError('切图坐标须是原图整数像素，不自动取整。')
            ident=item.get('id') or digest({'name':r['name'],'box':r['box']})[:24]
            if not isinstance(ident,str) or not ident or len(ident)>64 or not all(c.isalnum() or c in '_-' for c in ident):raise ValueError('素材编号无效。')
            if ident in ids or r['name'] in names:raise ValueError('素材编号与名称须唯一。')
            ids.add(ident);names.add(r['name']);r.update(id=ident,kind=item.get('kind','ui'),z_order=item.get('z_order',i),
                opaque_rect=item.get('opaque_rect') is True,requirements={k:True for k in REASONS if item.get(k) is True},
                control_id=item.get('control_id',ident),state=item.get('state','normal'),nine_slice=item.get('nine_slice',[0,0,0,0]),ui_metadata=copy.deepcopy(item.get('ui_metadata',{})),
                target_rect=item.get('target_rect',[r['box'][0],r['box'][1],r['box'][2]-r['box'][0],r['box'][3]-r['box'][1]]))
            if r['state'] not in ('normal','hover','pressed','disabled'):raise ValueError('控件状态无效。')
            if len(r['target_rect'])!=4 or any(type(x) is not int for x in r['target_rect']) or min(r['target_rect'][2:])<=0:raise ValueError('目标控件矩形无效。')
            if type(r['z_order']) is not int:raise ValueError('图层顺序须为整数。')
            if item.get('mask_png'):
                from asset_segmentation import decode_mask
                mask=decode_mask(item['mask_png'],(r['box'][2]-r['box'][0],r['box'][3]-r['box'][1]))
                key=hashlib.sha256(item['mask_png']).hexdigest();folder=self.folder/'masks';folder.mkdir(exist_ok=True)
                path=folder/(key+'.png');path.write_bytes(item['mask_png']);r.update(mask_file=path.relative_to(self.folder).as_posix(),mask_sha256=key,mask_method=item.get('mask_method','manual'))
            if item.get('imported_source'):
                imported=copy.deepcopy(item['imported_source'])
                key=imported.get('original_sha256','')
                if len(key)!=64 or any(c not in '0123456789abcdef' for c in key) or imported.get('file')!='imports/'+key+'.png' or imported.get('original')!='imports/'+key+'.original':raise ValueError('插入素材来源无效。')
                if sha(self.folder/imported['file'])!=imported['sha256'] or sha(self.folder/imported['original'])!=key:raise ValueError('插入素材指纹变化。')
                if imported['size']!=[r['box'][2]-r['box'][0],r['box'][3]-r['box'][1]]:raise ValueError('插入素材须保留原生尺寸；可以调整位置。')
                r['imported_source']=imported
            spec=digest(r);old=previous.get(ident)
            r['spec_digest']=spec
            if old and old['spec_digest']==spec:
                for key in ('output','history'):
                    if key in old:r[key]=copy.deepcopy(old[key])
            else:r['history']=(old.get('history',[])+([old['output']] if old and old.get('output') else []))[-30:] if old else []
            checked.append(r)
        def apply(state):state['regions']=checked
        return self.change(doc['revision'],apply)
    def insert_asset(self,data,name,expected_revision,source_sha256):
        """Insert an independent native-size image; retain its original and alpha."""
        if not isinstance(data,bytes) or not 0<len(data)<=40*1024*1024:raise ValueError('素材大小无效，最多40MiB。')
        doc=self.check_source()
        if doc['source_sha256']!=source_sha256:raise ValueError('画布已切换，请刷新后插入。')
        with Image.open(io.BytesIO(data)) as im:
            if im.width*im.height>40_000_000 or getattr(im,'n_frames',1)!=1:raise ValueError('请选择单张静态素材。')
            im.load();image=ImageOps.exif_transpose(im).convert('RGBA')
        w,h=image.size
        if w>doc['source_size'][0] or h>doc['source_size'][1]:raise ValueError('素材原生尺寸超过画布，请扩大画布或选择合适素材；未自动缩放。')
        key=hashlib.sha256(data).hexdigest();folder=self.folder/'imports';folder.mkdir(exist_ok=True)
        raw=folder/(key+'.original');normalized=folder/(key+'.png')
        if not raw.exists():raw.write_bytes(data)
        if sha(raw)!=key:raise ValueError('插入素材原件指纹变化。')
        image.save(normalized)
        from workbench_core import rowspec
        rows=[rowspec(self,r) for r in doc['regions']]
        label=Path(name).stem[:65] or '插入素材';base=label;index=1
        while any(r['name']==label for r in rows):index+=1;label=base+' '+str(index)
        ident=uuid.uuid4().hex[:24]
        rows.append(dict(id=ident,name=label,box=[0,0,w,h],opaque_rect=True,
            z_order=max((r['z_order'] for r in rows),default=-1)+1,
            imported_source=dict(file=normalized.relative_to(self.folder).as_posix(),sha256=sha(normalized),
                                 original=raw.relative_to(self.folder).as_posix(),original_sha256=key,size=[w,h])))
        with self.edit_scope('插入外部素材',expected_revision):
            self.set_regions(rows);saved=self.make_candidates([ident])
        return dict(asset_id=ident,revision=saved['revision'],size=[w,h],source_sha256=key,model_calls=0)

    def make_candidates(self,ids=None):
        doc=self.check_source()
        with Image.open(self.folder/'source.png') as im:image=im.convert('RGBA')
        for row in doc['regions']:
            if ids and row['id'] not in ids:continue
            current=self.read();r=next(x for x in current['regions'] if x['id']==row['id'])
            if r.get('output'):
                output=r['output'];path=self.folder/output['file']
                if sha(path)!=output['sha256']:raise ValueError('已完成素材指纹变化，不覆盖原证据。')
                continue
            if r.get('imported_source'):
                imported=r['imported_source'];path=self.folder/imported['file']
                if sha(path)!=imported['sha256']:raise ValueError('插入素材指纹变化。')
                with Image.open(path) as im:crop=im.convert('RGBA')
                method,reasons='imported_asset',[]
            else:
                method,reasons=route(image,dict(r,**r['requirements']))
                crop=image.crop(r['box'])
            candidate=crop
            if r.get('mask_file'):
                path=self.folder/r['mask_file']
                if sha(path)!=r['mask_sha256']:raise ValueError('蒙版已改变。')
                from asset_segmentation import apply_mask
                with Image.open(path) as m:candidate=apply_mask(crop,m.convert('L'),background=None)
            folder=self.folder/'candidates';folder.mkdir(exist_ok=True);path=folder/(r['id']+'-'+r['spec_digest'][:12]+'.png')
            candidate.save(path);stats=difference(crop,candidate)
            output=dict(file=path.relative_to(self.folder).as_posix(),sha256=sha(path),rgba_sha256=pixels(candidate),
                size=list(candidate.size),method=method,reasons=reasons,pixel_check=stats,
                state='needs_generation' if reasons else 'needs_mask' if method=='needs_mask' else 'needs_review' if method in ('estimated_mask','crop_candidate') else 'ready',
                source_box=r['box'],source_sha256=r.get('imported_source',{}).get('original_sha256',doc['source_sha256']),created_at=time.time())
            self.change(current['revision'],lambda state:next(x for x in state['regions'] if x['id']==r['id']).update(output=output))
        return self.read()
    def apply_generated(self,ident,path,*,mask=None,provenance=None,expected_sha256=None,expected_base_sha256=None):
        doc=self.check_source();row=next((r for r in doc['regions'] if r['id']==ident),None)
        if not row or not row.get('output'):raise ValueError('先切出本件基准候选。')
        if expected_base_sha256 and row['output']['sha256']!=expected_base_sha256:raise ValueError('当前素材基准已更新，未覆盖新版本。')
        operation=digest(dict(spec=row['spec_digest'],generated=sha(Path(path)),mask=hashlib.sha256(mask).hexdigest() if mask else None,provenance=provenance))
        if row['output'].get('operation_digest')==operation:return doc
        source=self.folder/row['output']['file']
        if sha(source)!=row['output']['sha256']:raise ValueError('基准素材已变化。')
        path=Path(path).resolve(strict=True)
        if expected_sha256 and sha(path)!=expected_sha256:raise ValueError('生图原返指纹不符。')
        with Image.open(path) as im:
            im.load()
            if im.format!='PNG' or im.size!=tuple(row['output']['size']):raise ValueError('补图必须与本件原生像素相同；整条HUD或方形返图不被自动拉伸裁切。')
            generated=im.convert('RGBA')
        with Image.open(source) as im:base=im.convert('RGBA')
        if mask is not None:
            from asset_segmentation import decode_mask
            selected=decode_mask(mask,base.size)
            if not selected.getbbox():raise ValueError('修补选区为空。')
            result=Image.composite(generated,base,selected)
            protected=selected.point(lambda x:255 if x==0 else 0)
            protection=difference(base,result,protected) if protected.getbbox() else None
            if protection and not protection['pixel_exact']:raise ValueError('修补改变了保护区域，未采用。')
        else:result=generated;protection=None
        key=digest(dict(base=row['output']['sha256'],generated=sha(path),mask=hashlib.sha256(mask).hexdigest() if mask else None,provenance=provenance))
        destination=self.folder/'candidates'/(ident+'-repair-'+key[:16]+'.png');result.save(destination)
        receipt=dict(file=destination.relative_to(self.folder).as_posix(),sha256=sha(destination),rgba_sha256=pixels(result),size=list(result.size),
            method='cut_and_generate' if mask else 'generated_replacement',operation_digest=operation,state='needs_review',source_sha256=doc['source_sha256'],source_box=row['box'],
            protected_pixel_check=protection,generated_source_sha256=sha(path),provenance=provenance,created_at=time.time())
        def apply(state):
            r=next(x for x in state['regions'] if x['id']==ident)
            if r['output'].get('sha256')==receipt['sha256']:return
            r.setdefault('history',[]).append(r['output']);r['output']=receipt
        return self.change(doc['revision'],apply)
    def reconstruction(self):
        doc=self.check_source();size=tuple(doc['source_size']);canvas=Image.new('RGBA',size);coverage=Image.new('L',size);draw=ImageDraw.Draw(coverage)
        unresolved=[]
        for row in sorted(doc['regions'],key=lambda r:r['z_order']):
            if not row.get('ui_metadata',{}).get('enabled',True):continue
            output=row.get('output')
            if not output:unresolved.append(row['id']);continue
            file=self.folder/output['file']
            if sha(file)!=output['sha256']:raise ValueError('回贴素材指纹改变。')
            with Image.open(file) as im:crop=im.convert('RGBA')
            x0,y0,x1,y1=row['box']
            if crop.size!=(x1-x0,y1-y0):raise ValueError('本件像素与回贴坐标不同。')
            # Transparent padding must not erase previously placed controls.
            # Binary ownership preserves original semitransparent pixel values;
            # alpha-compositing duplicate source pixels would alter their alpha.
            ownership=crop.getchannel('A').point(lambda value:255 if value else 0)
            canvas.paste(crop,(x0,y0),ownership);coverage.paste(255,(x0,y0,x1,y1),ownership)
            if output['state']!='ready':unresolved.append(row['id'])
            from slice_completion import blocker
            if blocker(row) and row['id'] not in unresolved:unresolved.append(row['id'])
        with Image.open(self.folder/'source.png') as original:source=original.convert('RGBA')
        transparent=source.getchannel('A').point(lambda value:0 if value else 255)
        empty=canvas.getchannel('A').point(lambda value:0 if value else 255)
        canvas.paste(source,(0,0),ImageChops.darker(transparent,empty))
        coverage=ImageChops.lighter(coverage,transparent)
        stats=difference(source,canvas,coverage) if coverage.getbbox() else dict(compared_pixels=0,different_pixels=0,max_channel_delta=None,mean_channel_delta=None,pixel_exact=False,status='not_compared')
        covered=coverage.histogram()[255];stats.update(revision=doc['revision'],coverage_pixels=covered,total_pixels=size[0]*size[1],
            complete_coverage=covered==size[0]*size[1],unresolved=unresolved,
            whole_page_pixel_exact=stats['pixel_exact'] and covered==size[0]*size[1] and not unresolved,
            engine_acceptance=False)
        canvas.save(self.folder/'reconstructed.png');ImageChops.difference(source,canvas).save(self.folder/'difference.png')
        write(self.folder/'reconstruction.json',stats);return stats
    def generation_requests(self):
        doc=self.read();result=[]
        for row in doc['regions']:
            output=row.get('output',{})
            completion=row.get('ui_metadata',{}).get('completion')
            if completion and completion.get('required'):
                from slice_completion import blocker
                if blocker(row):result.append(dict(asset_id=row['id'],name=row['name'],reasons=['独立控件形状需要生图补全'],reference=str(self.folder/output['file']),size=output['size'],source_box=row['box'],instructions=completion['prompt'],completion=completion,automatic_dispatch=False))
                continue
            if output.get('state')=='needs_generation':result.append(dict(asset_id=row['id'],name=row['name'],
                reasons=[REASONS[x] for x in output['reasons']],reference=str(self.folder/output['file']),size=output['size'],
                source_box=row['box'],instructions='只修补本件缺失区域；保持原尺寸、主体比例和已正确像素，不重绘其他控件。',model_policy='connected_host_current',automatic_dispatch=False))
        return result

    def export(self,parent,*,require_alpha=False):
        """Publish the selected current candidates, including repaired variants."""
        import re,shutil
        doc=self.check_source();parent=Path(parent).resolve(strict=True)
        if not parent.is_dir():raise ValueError('请选择导出文件夹。')
        rows=[r for r in doc['regions'] if r.get('ui_metadata',{}).get('enabled',True)]
        if not rows or any(not r.get('output') for r in rows):raise ValueError('先制作所选素材候选。')
        prepared=[]
        for row in rows:
            output=row['output'];source=self.folder/output['file']
            if sha(source)!=output['sha256']:raise ValueError('当前素材输出指纹变化。')
            with Image.open(source) as im:
                if require_alpha and ('A' not in im.getbands() or im.getchannel('A').getextrema()[0]==255):raise ValueError(row['name']+' 尚无实际透明像素；可关闭透明要求保留矩形裁切，或先精修蒙版。')
            prepared.append((row,source))
        out=parent/('切图与补图-'+time.strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:8]);out.mkdir()
        metadata=out/'.编辑数据';metadata.mkdir();shutil.copy2(self.folder/'source.png',metadata/'source.png');shutil.copy2(self.folder/'source.original',metadata/'source.original')
        records=[];assets=[]
        for index,(row,source) in enumerate(prepared,1):
            name=f'{index:03d}_'+re.sub(r'[^\w\-]+','_',row['name'])[:50]+'.png';target=out/name
            from compression_pipeline import deliver
            compression=deliver(source,target)
            record=dict(row,index=index,file='../'+name,export_box=row['box'],size=row['output']['size'],compression=compression,reviewed=row.get('ui_metadata',{}).get('reviewed',False))
            if row.get('mask_file'):
                source_mask=self.folder/row['mask_file'];target_mask=metadata/row['mask_file'];target_mask.parent.mkdir(exist_ok=True);shutil.copy2(source_mask,target_mask)
            completion=record.get('ui_metadata',{}).get('completion')
            if completion:
                for field in ('mask_file','raw_file','working_raw_file'):
                    if not completion.get(field):continue
                    original=Path(completion[field]);original=original if original.is_absolute() else self.folder/original
                    original=original.resolve(strict=True)
                    if not original.is_relative_to(self.folder):raise ValueError('补全原返或蒙版越界。')
                    relative=original.relative_to(self.folder);destination=metadata/relative;destination.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(original,destination)
                    completion[field]=relative.as_posix()
            if row.get('imported_source'):
                for key in ('file','original'):
                    imported=self.folder/row['imported_source'][key];destination=metadata/row['imported_source'][key]
                    destination.parent.mkdir(exist_ok=True);shutil.copy2(imported,destination)
            records.append(record)
            assets.append(dict(name=row['name'],file=name,design_id=doc['id'],control_id=row['control_id'],state=row['state'],target_rect=row['target_rect'],
                nine_slice=row['nine_slice'],pixel_size=row['output']['size'],method=row['output']['method'],status=row['output']['state'],
                compression=dict(compression,rgba_sha256=row['output']['rgba_sha256']),
                source_box=row['box'],source_sha256=doc['source_sha256'],provenance=row['output'].get('provenance')))
        write(metadata/'manifest.json',dict(version=3,source_size=doc['source_size'],source_pixels_sha256=doc['source_pixels_sha256'],source_sha256=doc['source_sha256'],regions=records,padding=0))
        from slice_completion import blocker
        write(out/'manifest.json',dict(schema=1,source_sha256=doc['source_sha256'],canvas=doc['source_size'],assets=assets,model_calls=None if any((r['output'].get('provenance') or {}).get('backend')=='configured_api' for r in rows) else 0,
            candidate_only=any(r['output']['state']!='ready' or blocker(r) for r in rows),completion_blockers=[issue for r in rows if (issue:=blocker(r))],engine_acceptance=False,raw_source='.编辑数据/source.original'))
        write(out/'generation-requests.json',self.generation_requests())
        if self.read()['revision']!=doc['revision']:raise ValueError('导出期间会话已变化，候选目录已保留，请刷新后重新导出。')
        return out
