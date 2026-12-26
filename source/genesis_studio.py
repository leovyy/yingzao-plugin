"""创世纪：可独立使用的宿主创作辅助与本地版本，不接管外部派发。"""
import studio_layers as layers
import genesis_native as native
import genesis_references as refs
import base64
import hashlib
import io
import json
import math
import os
from pathlib import Path
import uuid

from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageFilter

WRITES = {'spark','arrange','burst','pick','focus','unfocus','lineup','pin','unpin','handoff','stage','capture','observe','record', 'apply', 'select', 'remember', 'forget', 'export', 'letter', 'retype'}
PARAMS={
    'inspect':'', 'recall':'', 'lineup':'versions', 'propose':'tool mode choices direction',
    'focus':'base attribute box', 'unfocus':'base attribute',
    'arrange':'positions','burst':'ideas spark','pick':'idea chosen','spark':'parents',
    'proposals':'base group','adopt':'group proposal',
    'record':'source', 'select':'base', 'compare':'base target', 'preview':'base box size',
    'apply':'base box mask rgb target protect feather blend strength shape', 'export':'base size versions encoding', 'remember':'base attribute value exclude box intent', 'taste':'attribute',
    'forget':'choice', 'letter':'base box font px value rgb', 'retype':'base value',
}
WRITES.update(('cut','shelve','adopt'))
PARAMS.update(native.PARAMS)
PARAMS.update(refs.PARAMS)
PARAMS.update(layers.PARAMS)
WRITES.update(layers.WRITES)
OPS=sorted(PARAMS)
HELP = ('直接生图可用宿主原生工具，不要求计划、联网、精修或登记。'
        'studio.op=propose 可只给 requirement，默认逐字保留。'
        'taste 可按 attribute 查项目审美和相关案例，按保留、避开、探索分开，不自动采用。remember 可带 intent=keep/avoid/explore 和原像素 box，value 只描述这一处；经选取后 assist 可用 choices 带入，禁止将历史意见视为本次硬约束。'
        'inspect 查看项目来源和版本。lineup 用 versions 保存有序系列对照，不改变当前稿。写入带 request_id 与 expected_revision。'
        'focus 用 base、attribute 和原像素 box 标记可跨稿对照的同名细节，unfocus 移除该稿标记。仅供看图。recall 查已固定的项目参考。'
        'capture 附回图预览。实际看图后可 observe 附 sights，每项为 name、原图 box、reason。同名自动对照。'
        'proposals 用 base 回看多图审片，可用 group 指定原记录。adopt 用 group=source 和提案的 proposal 保存新构图与取舍依据。next 可按 idea 查原审片、待办和回图。保存不触发生图，反例只在原组有效。'
        'next 指定 base 时可返回最近审片 review_move。stop 建议停笔，repair 的 box 和 prompt 仅供局部重绘草拟，rethink 另起构图，inspect 待核实。艺术建议不替代 steps 的看图复核或回执核验。'
        'burst 用 ideas 记录任意创意，每项有 title、direction，可附 parents（版本或已有创意编号）。pick 用 idea 和 chosen 记录意向。stage 在 assist 下采用 idea 方向；direct 只绑定分支与显式 references，逐字传入本次 requirement，不追加旧构思或参考规则。revision_of 表示本次修改所参考的版本。arrange 用 positions 存画布坐标。'
        'inspect 的 spark 是画布选择的发散起点，不授权派发。继续探索时可将其 id 传给 burst 的 spark，未指定 parents 的方向继承起点。'
        'record 以 source 登记项目图片，apply 以 base 和 box 或 mask 局部换色或合成，可用 protect 保护矩形列表及 feather 向内羽化，box 支持 shape=radial 椭圆渐变，rgb 支持 blend=tint 保留明暗，strength 为 1 到 100，'
        'preview 按 box 选区和 size 上限看图，letter 以 box/font/px/rgb/value 新建单行字层，retype 仅改 value。select 切换版本，compare 比较，remember/recall/forget 管理项目选择。'
        'export 用 base 单张无损优化 PNG，或传 versions 将指定原尺寸作品按序打包 ZIP。encoding=smallest 允许逐幅比较无损 WebP 和 PNG。仅单图可选 size，缩放后按新尺寸校验。交付用 path，核对 delivery 中的格式、体积和校验结果。'
        '审片 patterns 按构图、用光与叙事区分惯性与呼应。有 probe 的提案回图后，next.steps 的 blind_comparison 可供独立同看，readback 仅在复审后对照证据。'
        '不发模型，不自动带入私有素材，不代替受管任务的对账、授权和验收。'+native.HELP+refs.HELP+layers.HELP)


def schema():
    text = dict(type='string')
    fields = {k:dict(text) for k in ('source','request_id','base','target','mask','attribute','value','exclude','choice','direction','tool','title','label','data','sha256','ticket','preview_sha256','finding','next_step')}
    for name, n in [('box',4), ('rgb',3), ('size',2)]:
        fields[name]=dict(type='array',items=dict(type='integer'),minItems=n,maxItems=n)
    fields['intent']=dict(type='string',enum=['keep','avoid','explore'])
    fields['encoding']=dict(type='string',enum=['png','smallest'])
    fields.update(versions=dict(type='array',items=text,uniqueItems=True),group=text,proposal=text)
    fields.update(refs.fields())
    fields.update(layers.fields())
    fields.update(verdict=dict(type='string',enum=['keep','explore','pass_over']),
                  discovery=text,composition=text,reason=text)
    def rows(required,**props):
        return dict(type='array',items=dict(type='object',properties=props,required=required,additionalProperties=False))
    fields.update(idea=text,revision_of=text,chosen=dict(type='boolean'),parents=fields['versions'],spark=text,
                  borrow=rows(['base','observation','name'],base=text,observation=text,name=text),
                  ideas=rows(['title','direction'],title=text,direction=text,parents=fields['versions'],kind=dict(type='string',enum=['rethink'])),
                  positions=rows(['id','x','y'],id=text,x=dict(type='number'),y=dict(type='number')),
                  sights=rows(['name','box','reason'],name=text,box=fields['box'],reason=text))
    fields.update(protect=dict(type='array',items=fields['box'],maxItems=64),
                  shape=dict(type='string',enum=['rect','radial']),
                  blend=dict(type='string',enum=['solid','tint']),
                  strength=dict(type='integer',minimum=1,maximum=100),
                  feather=dict(type='integer',minimum=0,maximum=128))
    fields.update(transparent=dict(type='boolean'),offset=dict(type='integer',minimum=0),final=dict(type='boolean'))
    fields.update(font=dict(type='string',enum=sorted(FONTS)),px=dict(type='integer',minimum=6,maximum=512),op=dict(type='string',enum=OPS),expected_revision=dict(type='integer',minimum=0),
                  choices=dict(type='array',items=text),mode=dict(type='string',enum=['original','assist','direct']))
    return dict(type='object',required=['op'],properties=fields,additionalProperties=False,description=HELP)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def string(value,limit=300):
    if not isinstance(value,str) or not value.strip() or len(value)>limit:
        raise ValueError('缺少有效文字或长度超限。')
    return value


def vector(value,n,maximum):
    if not isinstance(value,list) or len(value)!=n or not all(type(i) is int and 0<=i<=maximum for i in value):
        raise ValueError('坐标、尺寸或颜色分量无效。')
    return tuple(value)


def propose(requirement, spec, choices):
    # 原文模式不拼接基线、审美、网址或默认风格，工具名仅作宿主声明，不能证明已接入。
    original=string(requirement,64000)
    selected=[]
    mode=spec.get('mode','original')
    if mode in ('original','direct'):
        if spec.get('direction') or spec.get('choices'):
            raise ValueError('原文模式不混入其他内容，追加方向请使用 assist。')
        prompt=original
    elif mode=='assist':
        ids=spec.get('choices',[])
        if not isinstance(ids,list) or any(not isinstance(k,str) or k not in choices for k in ids):
            raise ValueError('选择不存在或已撤回。')
        notes=[]
        if spec.get('direction'):notes.append(string(spec['direction'],24000))
        for k in ids:
            row=choices[k]
            selected.append(k)
            # 负面取舍绝不能作为正面提示重放，探索项也不能变成硬约束。
            if row.get('intent'):
                lead={'keep':'可以延续','avoid':'请避开','explore':'可以另试'}[row['intent']]
                part=lead+'（'+row['attribute']+'）'+row['value']
                if row['exclude']:
                    tail=row['exclude']
                    if not tail.startswith(('不照搬','不沿用','不复制','避免','不要','不借')):tail='不沿用：'+tail
                    part+=('' if part.endswith(('。','！','？','.','!','?')) else '。')+tail
                notes.append(part)
                continue
            notes.append('仅参考'+row['attribute']+'：'+row['value']+'。排除：'+row['exclude'])
        prompt=original+('\n\n以下仅为可选视觉方向，以本次原文为准。\n'+'\n'.join(notes) if notes else '')
    else:raise ValueError('不支持的提示词模式。')
    return dict(status='draft',prompt=prompt,prompt_sha256=digest(prompt.encode()),choices=selected,
                declared_tool=spec.get('tool'),dispatched=False,automatic_replay=False,
                instruction='这是本地草案。选择仅供本项目，发送前核对实际工具、内容与授权。')


def managed_image(doc):
    # 按任务种类识别历史项目，不修改旧工程或把模型、动画任务当成静态图。
    route=doc.get('api_plugin') or {}
    return not route.get('studio_only') and route.get('kind') in ('image','posters','novel','game_ui','web_ui')


def output_sources(doc):
    # 原件可能同时出现在宿主钩子和流程回执中。同款按指纹合并，不把参考附件算作出图。
    result={}
    def add(file,target=None):
        if not file or not file.get('sha256') or not file.get('file'):return
        if Path(file['file']).suffix.lower() not in ('.png','.jpeg','.jpg','.webp'):return
        name='output:'+file['sha256']
        if name not in result or target:
            result[name]=dict(file,deliverable_id=target)
    for row in doc.get('host_image_calls',{}).values():
        if row.get('status')=='returned' and row.get('revision')==doc['input_revision']:
            add(row.get('artifact'),row.get('deliverable_id'))
    for row in doc.get('external_steps',{}).values():
        if row.get('status')=='returned' and row.get('input_revision')==doc['input_revision']:
            for file in row.get('files',[]):add(file,row.get('target_profile',{}).get('deliverable_id'))
    for v in doc.get('design_versions',[]):
        if v['id']==doc.get('design_version') and v.get('input_revision',doc['input_revision'])==doc['input_revision']:add(v)
    for asset in doc.get('assets',[]):
        for v in asset.get('versions',[]):
            if v['id']==asset.get('current_version') and v.get('input_revision',doc['input_revision'])==doc['input_revision']:
                add(v,asset.get('deliverable_id'))
    return result


def sources(doc):
    # 只接受项目内已登记的附件和已返回的宿主原件，不暴露任意文件读取接口。
    result={'input:'+r['id']:r for r in doc.get('attachments',[])}
    for key,row in doc.get('host_image_calls',{}).items():
        if row.get('status')=='returned' and row.get('artifact'):
            result['host:'+key]=row['artifact']
    if managed_image(doc):result.update(output_sources(doc))
    return result


def load_image(path,sha):
    if path.stat().st_size>48*1024*1024:raise ValueError('母版文件超过 48 MiB。')
    data=path.read_bytes()
    if digest(data)!=sha:raise ValueError('原件指纹变化，未覆盖或重发。')
    with Image.open(io.BytesIO(data)) as im:
        if im.format!='PNG' or im.mode not in ('RGBA','RGB') or data[24]!=8 or im.width*im.height>16000000 or getattr(im,'is_animated',False):
            raise ValueError('精确路径需要 1600 万像素以内的静态 RGB／RGBA 8 位 PNG。')
        if im.getexif().get(274,1)!=1:raise ValueError('需先校正方向，避免选错区域。')
        return im.convert('RGBA')


def delta(a,b):
    if a.size!=b.size:raise ValueError('尺寸不同，不能比较同坐标像素。')
    # 不用 alpha 判定 RGB 差异，完全透明像素里的隐藏颜色同样受保护。
    channels=ImageChops.difference(a,b).split()
    d=channels[0]
    for other in channels[1:]:d=ImageChops.lighter(d,other)
    return d.point([0]+[255]*255)


def compare(before,after,allowed=None):
    diff=delta(before,after)
    result=dict(changed=diff.histogram()[255],bounds=diff.getbbox())
    if allowed is not None:
        outside=ImageChops.subtract(diff,allowed.point([0]+[255]*255))
        if outside.getbbox():raise ValueError('保护区有变化，不能保存为已核验版本。')
        if not result['changed']:raise ValueError('选区未发生变化。')
        result['outside_changed']=0
    return result


def bounds(im,box):
    x,y,r,b=vector(box,4,max(im.size))
    if not (x<r<=im.width and y<b<=im.height):raise ValueError('选区超出母版。')
    return x,y,r,b


def preview(img,spec):
    # 预览先裁后缩，保留母版坐标。图像仅响应本次明确的宿主读取请求。
    rect=bounds(img,spec['box']) if 'box' in spec else (0,0,*img.size)
    pic=img.crop(rect)
    limit=vector(spec.get('size',[1024,1024]),2,2048)
    if not all(limit):raise ValueError('预览尺寸无效。')
    pic.thumbnail(limit,Image.Resampling.LANCZOS)
    buf=io.BytesIO()
    pic.save(buf,'PNG')
    data=buf.getvalue()
    if len(data)>4*1024*1024:raise ValueError('预览太大，请缩小尺寸或选区。')
    return dict(box=list(rect),size=list(pic.size),preview_sha256=digest(data),
                inspection_image=dict(type='image',mimeType='image/png',data=base64.b64encode(data).decode('ascii')))


def audition(state,spec,fetch):
    # 仅为当前 Agent 生成只读试映预览。每幅独立取景，原图与版本不变。
    keys=spec.get('versions')
    if not isinstance(keys,list) or not keys or any(string(k) not in state['versions'] for k in keys) or len(set(keys))!=len(keys):
        raise ValueError('需要本项目内不重复的候选列表。')
    w,h=vector(spec.get('size',[320,480]),2,2048)
    if not w or not h or (w+8)*len(keys)>2048:
        raise ValueError('试映预览过宽，请减小单幅宽度或分组查看。')
    attr=string(spec['attribute'],40) if 'attribute' in spec else None
    # 只读试映每稿一个框，共用上方总宽度限制。写入用的联动重绘仍只接受两个选区。
    regions=spec.get('regions')
    if 'regions' in spec and (attr or len(keys)<2 or not isinstance(regions,list) or len(regions)!=len(keys)):
        raise ValueError('局部对照至少需要两个版本，每幅各一个选区，不能同时指定同名标记。')
    sheet=Image.new('RGBA',((w+8)*len(keys)-8,h),'#171619')
    frames=[]
    for i,k in enumerate(keys):
        row=state['versions'][k]
        im=fetch(k)
        box=regions[i] if regions else None
        if attr:
            box=row.get('focus',{}).get(attr)
            if not box:
                note=next((n for n in row.get('observations',[]) if n['id']==row.get('sight_note')),{})
                box=note.get('sights',{}).get(attr,{}).get('box')
            if not box:raise ValueError('所选稿件缺少同名标记，请先确认该处或查看整图。')
        if regions or attr:
            im=im.crop(bounds(im,box))
        im.thumbnail((w,h),Image.Resampling.LANCZOS)
        x=i*(w+8)+(w-im.width)//2;y=(h-im.height)//2
        sheet.alpha_composite(im,(x,y))
        frames.append(dict(base=k,sha256=row['sha256'],box=box,display=[x,y,x+im.width,y+im.height]))
    return dict(frames=frames,human_confirmed=False,**preview(sheet,dict(size=list(sheet.size))))


FONTS={'msyh':'msyh.ttc','msyh-bold':'msyhbd.ttc','simsun':'simsun.ttc'}


def lettering(fetch,versions,base,spec):
    # 修改字层时只接受新文字。从同一干净底图重新排版，不涂抹旧字或改动其他区域。
    prev=fetch(base)
    old=versions[base].get('layer')
    if spec['op']=='retype':
        if not old:raise ValueError('该版本没有独立字层。')
        params=dict(old)
    else:
        params=dict(plate=base,box=spec.get('box'),font=spec.get('font'),px=spec.get('px'),rgb=spec.get('rgb'))
    plate=fetch(params['plate'])
    x,y,r,b=bounds(plate,params['box'])
    if (x,y,r,b)==(0,0,*plate.size):raise ValueError('需要保留字层之外的保护区。')
    color=vector(params['rgb'],3,255)
    px=params['px']
    if type(px) is not int or not 6<=px<=512:raise ValueError('字号须为 6 至 512 像素。')
    name=params['font']
    if name not in FONTS:raise ValueError('需要可用的本机字体。')
    path=Path(os.environ.get('WINDIR','C:/Windows'))/'Fonts'/FONTS[name]
    if not path.is_file():raise ValueError('缺少指定字体，不自动替换。')
    data=path.read_bytes()
    if params.get('font_sha256',digest(data))!=digest(data):raise ValueError('原字体指纹变化。')
    params.update(font_sha256=digest(data),value=string(spec.get('value'),120))
    text=params['value']
    if not text.isprintable():raise ValueError('当前仅支持单行字层。')
    font=ImageFont.truetype(io.BytesIO(data),px)
    missing=bytes(font.getmask(chr(0x10ffff)))
    if any(not c.isspace() and bytes(font.getmask(c))==missing for c in set(text)):
        raise ValueError('字体可能缺字，需换字层。')
    # 固定左侧基准和顶端升部线，不因日期的字形边界改变而移动基线。
    l,t,u,v=font.getbbox(text,anchor='la')
    if l<0 or t<0 or u>r-x or v>b-y:raise ValueError('文字超出字层，未缩字或移动。')
    overlay=Image.new('RGBA',(r-x,b-y))
    ImageDraw.Draw(overlay).text((0,0),text,font=font,anchor='la',fill=(*color,255))
    result=plate.copy()
    result.alpha_composite(overlay,(x,y))
    mask=Image.new('L',plate.size)
    mask.paste(255,(x,y,r,b))
    return result,mask,dict(parent=base,layer=params)


def modify(base,spec,fetch):
    if ('box' in spec)==('mask' in spec) or ('rgb' in spec)==('target' in spec):
        raise ValueError('须提供一种选区和一种修改方式。')
    shape=spec.get('shape','rect')
    if shape not in ('rect','radial') or ('mask' in spec and 'shape' in spec):
        raise ValueError('矩形和椭圆渐变只用于框选范围。')
    if 'box' in spec:
        x,y,r,b=bounds(base,spec['box'])
        mask=Image.new('L',base.size)
        if shape=='radial':
            # 从内圈沿椭圆半径柔和衰减。先生成固定大小的灰度蒙版，缩放后再应用保护区。
            def fade(i):
                t=min(1,max(0,(i/180-.32)/.68))
                return round(255*(1-t*t*(3-2*t)))
            ramp=Image.radial_gradient('L').point([fade(i) for i in range(256)])
            mask.paste(ramp.resize((r-x,b-y),Image.Resampling.BILINEAR),(x,y))
        else:
            mask.paste(255,(x,y,r,b))
    else:
        mask=fetch(spec['mask']).getchannel('A')
        if mask.size!=base.size:raise ValueError('蒙版尺寸不一致。')
    # 手动保护的脸、文字等区域优先于蒙版；羽化只向内扩散，不把半透明影响带到保护区。
    protected=spec.get('protect',[])
    if not isinstance(protected,list) or len(protected)>64:raise ValueError('保护框应为坐标列表。')
    for rect in protected:mask.paste(0,bounds(base,rect))
    feather=spec.get('feather',0)
    if type(feather) is not int or not 0<=feather<=128:raise ValueError('羽化半径须为 0 至 128 像素。')
    if feather:
        soft=mask.filter(ImageFilter.GaussianBlur(feather))
        ramp=soft.point([min(255,max(0,round((i-128)*255/127))) for i in range(256)])
        mask=ImageChops.darker(mask,ramp)
    if not mask.getbbox() or mask.getextrema()[0]>0:
        raise ValueError('精确局部修改需要非空选区和保护区。')
    if 'rgb' in spec:
        color=vector(spec['rgb'],3,255)
        blend=spec.get('blend','solid')
        strength=spec.get('strength',100)
        if blend not in ('solid','tint') or type(strength) is not int or not 1<=strength<=100:
            raise ValueError('请选择纯色或保留明暗，强度须为 1 到 100 的整数。')
        if blend=='tint':
            # 将目标色的色差等比收缩到可用范围，保留每个像素的亮度及纹理，避免逐通道截断高光。
            luma=base.convert('L')
            center=sum(c*w for c,w in zip(color,(299,587,114)))/1000
            delta=[c-center for c in color]
            table=[]
            for y in range(256):
                scale=min(1,y/max(1e-6,-min(delta)),(255-y)/max(1e-6,max(delta)))
                table.append([round(y+d*scale) for d in delta])
            patch=Image.merge('RGB',tuple(luma.point(list(channel)) for channel in zip(*table)))
        else:
            patch=Image.new('RGB',base.size,color)
        if strength<100:mask=mask.point([round(i*strength/100) for i in range(256)])
        patch.putalpha(base.getchannel('A'))
    else:
        if 'blend' in spec or 'strength' in spec:raise ValueError('合成目标不接受换色选项。')
        patch=fetch(spec['target'])
        if patch.size!=base.size or patch.info.get('icc_profile')!=base.info.get('icc_profile'):
            raise ValueError('合成需要一致的尺寸与颜色配置。')
    out=Image.composite(patch,base,mask)
    out.info=dict(base.info)
    return out,mask


def save(store,pid,im):
    buf=io.BytesIO()
    im.save(buf,'PNG',icc_profile=im.info.get('icc_profile'))
    data=buf.getvalue()
    sha=digest(data)
    rel='genesis/'+sha+'.png'
    path=store.file(pid,rel)
    path.parent.mkdir(exist_ok=True)
    if not path.exists():
        # 同卷临时写入后只链接到尚不存在的内容地址，绝不覆盖已归档文件。
        temp=path.with_name(uuid.uuid4().hex+'.tmp')
        try:
            temp.write_bytes(data)
            try:os.link(temp,path)
            except FileExistsError:pass
        finally:temp.unlink(missing_ok=True)
    actual=load_image(path,sha)
    if actual.tobytes()!=im.tobytes():raise ValueError('导出回读与母版不一致。')
    return dict(file=rel,sha256=sha,size=list(actual.size)),actual

def _load(db,pid):
    row=db.execute('SELECT document FROM genesis_work WHERE pid=?',(pid,)).fetchone()
    return json.loads(row[0]) if row else dict(revision=0,current=None,versions={},choices={})


def board_change(state,spec):
    # 画布只维护关系和布局，不能切换底稿、伪造回图或从连线推断素材授权。
    ideas=state.setdefault('ideas',{})
    nodes=set(state['versions'])|set(ideas)
    if spec['op']=='spark':
        # 待探索只表达本项目的创作意向。不模拟对话、不自动生成，空列表撤回。
        parents=spec.get('parents')
        if not isinstance(parents,list) or any(string(k) not in nodes for k in parents) or len(set(parents))!=len(parents):
            raise ValueError('起点必须为本项目不同的作品或灵感。')
        state['spark']=dict(id=uuid.uuid4().hex,parents=parents) if parents else None
        return dict(spark=state['spark'],dispatched=False)
    if spec['op']=='pick':
        key=string(spec.get('idea'))
        if key not in ideas or type(spec.get('chosen')) is not bool:raise ValueError('无效灵感选择。')
        ideas[key]['chosen']=spec['chosen']
        return dict(idea=key,chosen=spec['chosen'])
    if spec['op']=='arrange':
        positions=spec.get('positions')
        if not isinstance(positions,list):raise ValueError('需要画布坐标。')
        updates={}
        for p in positions:
            if not isinstance(p,dict) or set(p)!={'id','x','y'}:raise ValueError('画布节点无效。')
            key=string(p['id'])
            if key not in nodes or key in updates:raise ValueError('节点不属于本项目或重复。')
            point=[p['x'],p['y']]
            if not all(type(v) in (int,float) and abs(v)<=2**53-1 and math.isfinite(v) for v in point):
                raise ValueError('无效画布坐标。')
            updates[key]=point
        state.setdefault('positions',{}).update(updates)
        return dict(moved=len(updates))
    batch=spec.get('ideas')
    parents_default=[]
    if 'spark' in spec:
        active=state.get('spark')
        if not active or active['id']!=spec['spark']:raise ValueError('探索起点已变更。')
        parents_default=active['parents']
        state['spark']=None
    if not isinstance(batch,list) or not batch:raise ValueError('需要创意内容。')
    made=[]
    for item in batch:
        if not isinstance(item,dict) or set(item)-{'title','direction','parents','kind'}:raise ValueError('无效灵感内容。')
        parents=item.get('parents',parents_default)
        if not isinstance(parents,list) or any(string(k) not in nodes for k in parents) or len(set(parents))!=len(parents):
            raise ValueError('只能从项目内已有节点延伸。')
        key=uuid.uuid4().hex
        ideas[key]=dict(title=string(item.get('title'),100),direction=string(item.get('direction'),24000),parents=parents,chosen=False)
        # 工作台保存全幅构思时标记用途。旧灵感不加字段，重开页面后仍能区分局部重绘。
        if 'kind' in item:
            if item['kind']!='rethink':raise ValueError('不支持的创作分支。')
            ideas[key]['kind']='rethink'
        made.append(key)
    return dict(created=made,dispatched=False)


def borrow_sights(state,spec,fetch,store):
    # 定位时核对原始观察编号，避免后续同名标记悄悄替换输入图。
    items=spec['borrow']
    if not isinstance(items,list) or not items or spec.get('mode') not in ('direct','assist'):
        raise ValueError('请选择要参考的视觉记忆和绑定模式。')
    ids=spec.get('references',[])
    if not isinstance(ids,list):raise ValueError('参考编号必须为列表。')
    ids=list(ids)
    regions={(card['base'],tuple(card['box'])) for key in ids if (card:=state['pins'].get(string(key)))}
    for item in items:
        if not isinstance(item,dict) or set(item)!={'base','observation','name'}:raise ValueError('视觉记忆需要版本、观察和名称。')
        base,name,obs=(string(item[k]) for k in ('base','name','observation'))
        rows=native.world(state,dict(versions=[base],attribute=name),string)['motifs'].get(name,[])
        if not rows or rows[0]['observation']!=obs:raise ValueError('标记已更新或撤回，请重新查看本项目的视觉记忆。')
        entry=rows[0]
        region=(base,tuple(entry['box']))
        if region in regions:raise ValueError('同一视觉区域不能重复借用。')
        regions.add(region)
        # 多幕共用同一张人物参考时复用原有裁片，撤回时所有未领取的草案一起失效。
        prior=next((k for k,c in state['pins'].items() if c.get('observation')==obs
                    and c['base']==base and c['attribute']==name and c['box']==entry['box']),None)
        if prior:
            ids.append(prior)
            continue
        key=uuid.uuid4().hex
        card=refs.pin(state,dict(box=entry['box'],attribute=name,value=entry['reason'],exclude='该区域之外的画面'),
                      base,key,fetch,bounds,store,string)
        card.update(observation=obs,preview_sha256=entry['preview_sha256'])
        ids.append(key)
    return dict(spec,references=ids)


def taste(root,pid,choices,query,attribute):
    """分开项目取舍和检索联想，无需把图片或历史要求传给模型。"""
    from aesthetic_library import guidance
    lanes={'keep':[], 'avoid':[], 'explore':[]}
    seen={}
    for ident,row in reversed(list(choices.items())):
        if attribute and attribute.casefold() not in row['attribute'].casefold():continue
        intent=row.get('intent','keep')
        lanes[intent].append(dict(row,choice=ident))
        seen.setdefault(row['attribute'].strip().casefold(),set()).add(intent)
    # 同主题相反意见并列保留，让下一次创作自行选择，不能擅自推断全局偏好。
    tension=sorted(k for k,v in seen.items() if {'keep','avoid'}<=v)
    related=[]
    for row in guidance(root,query,pid,structured=True):
        part={'liked':[], 'disliked':[]}
        for vote in row.get('case_feature_choices',[]):
            kind=vote.get('choice')
            if kind in part and isinstance(vote.get('text'),str):
                part[kind].append(vote['text'][:240])
        if any(part.values()):
            related.append(dict(case_id=row['case_id'],source=row['source'],keep=part['liked'][:5],avoid=part['disliked'][:5]))
    return dict(lanes=lanes,contrasts=tension,related=related,scope='project',dispatched=False,
                instruction='仅作视觉参考。按需用 preview 复看具体版本或选区。相反取舍分支探索，相关案例不代表当前选择。')


def execute(app,pid,requirement,spec,*,_director=False):
    if not isinstance(spec,dict) or not isinstance(spec.get('op'),str) or spec.get('op') not in OPS or set(spec)-schema()['properties'].keys():
        raise ValueError('无效的创世纪操作。')
    op=spec['op']
    # 忽略多余字段会产生“已执行保护”的错觉，按动作拒绝误用。
    allowed=set(PARAMS[op].split())|{'op'}
    if op in WRITES:allowed.update(('request_id','expected_revision'))
    if set(spec)-allowed:raise ValueError('操作包含不适用的参数。')
    for field in set(spec)&{'observation','ticket','tool','source','base','target','mask','choice','font'}:string(spec[field])
    attrs=dict(model_calls=0,network_calls=0,project_id=pid)
    if op=='capabilities':return dict(attrs,**refs.capabilities())
    if not pid and op=='inspect':
        return dict(attrs,actions=OPS,instruction=HELP,host_work_unrestricted=True)
    if not pid and op=='propose':return dict(attrs,**propose(requirement,spec,{}))
    if op=='open':
        if pid:raise ValueError('open 用于新建或恢复独立项目。')
        return native.open_project(app,requirement,spec,string)
    if not pid:raise ValueError('需要项目编号。')
    doc=app.store.get(pid)
    if doc.get('deleted_at'):raise ValueError('项目不可用。')
    # 受管原任务继续使用原来的派发与验收。只有编辑器自己的局部重绘可走导演回执。
    # 本地读图、审片和草案不派发请求。原生领取和写回仅限经导演校验的同一重绘单。
    editorial=('redraw','observe','cut','screening','audition','world','next','plan_fix')
    owned=_director and op in ('handoff','receive','capture')
    local=managed_image(doc) and (owned or op in editorial)
    if not local and (op in native.PARAMS or op in ('handoff','plan_fix','redraw')) and not doc.get('api_plugin',{}).get('studio_only'):
        raise ValueError('自由创作回执只属于独立项目，不能改变既有受管任务。')
    inputs=sources(doc)
    with app.connection() as db:
        # 项目修订和回执同事务提交。旧任务无需改表或迁移，回滚插件可继续读取原项目。
        db.execute('CREATE TABLE IF NOT EXISTS genesis_work(pid TEXT PRIMARY KEY,document TEXT NOT NULL)')
        db.execute('CREATE TABLE IF NOT EXISTS genesis_ops(pid TEXT,request TEXT,hash TEXT,response TEXT,PRIMARY KEY(pid,request))')
        if op in WRITES:
            request=string(spec.get('request_id'))
            payload=dict(spec,requirement=requirement) if op=='stage' else spec
            sig=digest(json.dumps(payload,ensure_ascii=False,sort_keys=True,allow_nan=False).encode())
            if op=='export' and not db.execute('SELECT 1 FROM genesis_ops WHERE pid=? AND request=?',(pid,request)).fetchone():
                # 编码时不占用写锁。入账前重新核对请求编号和项目修订，不能把旧画面挂到新版本。
                from studio_delivery import prepare
                snapshot=_load(db,pid)
                if type(spec.get('expected_revision')) is not int or spec['expected_revision']!=snapshot['revision']:
                    raise ValueError('项目版本已变化，先读取当前分支。')
                prepared=prepare(app.store,pid,snapshot,spec)
            db.execute('BEGIN IMMEDIATE')
            old=db.execute('SELECT hash,response FROM genesis_ops WHERE pid=? AND request=?',(pid,request)).fetchone()
            if old:
                if old[0]!=sig:raise ValueError('同一请求编号已绑定其他输入。')
                response=json.loads(old[1])
                if op=='export' and response.get('delivery'):
                    # 交付件可能是 ZIP 或 WebP，按最终文件指纹复核，不能送入底稿 PNG 解码器。
                    from studio_delivery import fingerprint
                    path=app.store.file(pid,response['file'])
                    if not path.is_file() or fingerprint(path)!=response['sha256']:raise ValueError('交付文件指纹变化。')
                    response['path']=str(path)
                elif response.get('file'):load_image(app.store.file(pid,response['file']),response['sha256'])
                if response.get('original'):load_image(app.store.file(pid,response['original']),response['source_sha256'])
                if op=='handoff':
                    return dict(project_id=pid,ticket=spec['ticket'],idempotent=True,automatic_replay=False)
                if op=='stage':
                    # 旧回执只用于对账，不再提供可重复发送的参数。
                    latest=_load(db,pid)['tickets'][request]
                    return dict(project_id=pid,idempotent=True,ticket=request,status=latest['status'],automatic_replay=False)
                return dict(response,idempotent=True)
        if op=='receive':db.execute('BEGIN IMMEDIATE')
        state=_load(db,pid)
        tickets=state.setdefault('tickets',{})
        if local and owned:
            owner=spec.get('request_id' if op=='receive' else 'ticket')
            if 'redraw' not in tickets.get(owner,{}):raise ValueError('只允许处理本项目的重绘回执。')
        rev=state['revision']
        attrs.update(revision=rev,current=state['current'])
        versions=state['versions']
        choices=state['choices']
        pins=state.setdefault('pins',{})
        def read_card(card):
            path=app.store.file(pid,card['file'])
            return path,load_image(path,card['sha256'])
        def fetch(key):
            if key not in versions:raise ValueError('本项目中没有该版本。')
            item=versions[key]
            return load_image(app.store.file(pid,item['file']),item['sha256'])
        if op in ('receive','arrival'):return native.transfer(db,pid,state,spec,attrs,string)
        def save_card(pic):
            return save(app.store,pid,pic)[0]
        if op=='inspect':
            summary={k:{f:r.get(f) for f in ('label','status','version','prompt_sha256','ingested','shelved')} for k,r in tickets.items()}
            # 早期采集记录的 base 仅表示当时选稿，不能推断它参与了新图生成。
            for v in versions.values():
                if v.get('ticket') and not tickets[v['ticket']].get('feedback_preview'):v['derived_from']=None
            redraws={k:dict(base=v['redraw']['base'],intent=v['redraw']['intent'],box=v['redraw']['box'],
                            status=v['status'],tool=v['declared_tool'],sha256=refs.seal(v),prompt=v['redraw']['prompt'])
                     for k,v in tickets.items() if 'redraw' in v and not v.get('shelved') and v['status']!='captured'}
            return dict(attrs,redraws=redraws,taste_count=len(choices),versions=versions,lineup=state.get('lineup',[]),tickets=summary,sources={k:v['sha256'] for k,v in inputs.items()},instruction=HELP,
                        ideas=state.get('ideas',{}),positions=state.get('positions',{}),spark=state.get('spark'),
                        unseen=[k for k,v in versions.items() if not v.get('observations')])
        if op=='taste':
            topic=string(spec['attribute']) if 'attribute' in spec else ''
            return dict(attrs,**taste(app.root,pid,choices,topic or requirement or doc['requirement'],topic))
        if op=='recall':return dict(attrs,choices=choices,pins=pins)
        if op=='proposals':
            import studio_selection
            return dict(attrs,**studio_selection.proposals(db,pid,state,spec))
        if op=='screening':return dict(attrs,**native.screening(state))
        if op=='audition':return dict(attrs,**audition(state,spec,fetch))
        if op=='world':return dict(attrs,**native.world(state,spec,string))
        if op=='next':
            reply=dict(attrs,**native.next_steps(state,spec,string))
            if 'base' in spec:
                import studio_selection
                # 审片动作只回答这一稿如何处理。不能覆盖待核对的原像素问题、回执或作者取舍。
                move=studio_selection.review_move(db,pid,state,spec['base'],fetch)
                if move:reply['review_move']=move
                if versions[spec['base']].get('review_target'):
                    reply['review_target']=versions[spec['base']]['review_target']
            return reply
        if op=='detail':
            selected,_=refs.select(state,[spec.get('choice')],fetch,read_card,string)
            card=selected[0]
            return dict(attrs,card=card,**preview(read_card(card)[1],spec))
        if op in ('stage','propose') and spec.get('mode')=='assist' and isinstance(spec.get('choices'),list):
            for ident in spec['choices']:
                row=choices.get(ident) if isinstance(ident,str) else None
                if row and row.get('intent'):
                    if versions[row['base']]['sha256']!=row['sha256']:raise ValueError('取舍原稿已变更。')
                    fetch(row['base'])
        if op=='propose':return dict(attrs,**propose(requirement or doc['requirement'],spec,choices))
        base=spec.get('base',state['current'])
        if op in ('isolate','directions'):
            im=fetch(string(base))
            return dict(attrs,local_inference=True,**layers.operation(op,im,versions[base],spec,versions,read_card,save_card,bounds,vector,string))
        if op=='plan_fix':return dict(attrs,**refs.plan(state,base,spec.get('observation'),fetch))
        if op=='preview':
            pic=fetch(base)
            return dict(attrs,base=base,sha256=versions[base]['sha256'],**preview(pic,spec))
        if op=='compare':return dict(attrs,**compare(fetch(base),fetch(spec.get('target'))))
        if type(spec.get('expected_revision')) is not int or spec['expected_revision']!=rev:
            raise ValueError('项目版本已变化，先读取当前分支。')
        key=uuid.uuid4().hex
        reply=dict(attrs,request_id=request,revision=rev+1,accepted=False,model_calls=0)
        if op=='shelve':
            # 搁置仅从创作待办中移走该票据，不声称取消外部任务。已领参数仍可接收迟到回图。
            row=tickets.get(spec.get('ticket'))
            if not row or row.get('shelved') or row['status'] not in ('awaiting_handoff','prepared'):
                raise ValueError('仅可搁置尚无回图的草案。')
            row['shelved']=string(spec.get('reason'),1200)
            reply.update(ticket=spec['ticket'],status=row['status'],shelved=row['shelved'],automatic_replay=False)
        elif op=='adopt':
            import studio_selection
            reply.update(studio_selection.adopt(db,pid,state,spec,fetch))
            # 不同窗口保存同一提案时复用分支，保留请求回执，不制造新修订。
            if not reply['created']:reply.update(revision=rev,idempotent=True)
        elif op=='cut':
            # 导演记录只表达本轮取舍。需要发散时可以顺手落到画布，不触发生图或改变用户选稿。
            reply['cut']=native.cut(state,spec,fetch,string)
            if 'ideas' in spec:
                batch=spec['ideas']
                if not isinstance(batch,list) or any(not isinstance(b,dict) for b in batch):
                    raise ValueError('探索方向必须是灵感列表。')
                reply.update(board_change(state,dict(op='burst',ideas=[dict(b,parents=b.get('parents',[spec['base']])) for b in batch])))
                reply['cut']['created']=reply['created']
        elif op in ('spark','arrange','burst','pick'):
            reply.update(board_change(state,spec))
        elif op=='lineup':
            # 只保存有序对照，不切换当前图，也不能用它代替人工选稿或验收。
            ordered=spec.get('versions')
            if not isinstance(ordered,list) or len(set(string(i) for i in ordered))!=len(ordered):
                raise ValueError('请按顺序提供无重复的版本列表。')
            for version in ordered:fetch(version)
            state['lineup']=ordered
            reply['lineup']=ordered
        elif op in ('focus','unfocus'):
            # 同名焦点跨稿对照，各自绑定原像素坐标。看图标记不产生参考图或生成约束。
            pic=fetch(string(spec.get('base')))
            name=string(spec.get('attribute'),40).strip()
            marks=versions[base].setdefault('focus',{})
            if op=='focus':
                marks[name]=list(bounds(pic,spec.get('box')))
                reply['box']=marks[name]
            elif marks.pop(name,None) is None:
                raise ValueError('该稿没有此焦点。')
            reply.update(base=base,attribute=name)
        elif op=='pin':
            reply['pin']=refs.pin(state,spec,base,key,fetch,bounds,lambda im:save(app.store,pid,im),string)
        elif op=='unpin':
            if not pins.pop(spec.get('choice'),None):raise ValueError('区域不存在或已撤回。')
        elif op=='redraw':
            # 页面只创建本地草案；真正领取仍由宿主核对摘要并且只能执行一次。
            im=fetch(string(base))
            target=None
            if 'group' in spec:
                import studio_selection
                target=studio_selection.repair_target(db,pid,state,base,spec)
            plan=layers.redraw_plan(im,versions[base],spec,bounds,read_card,string,save_card)
            plan['base']=base
            # 只把复核目标留在本地票据，绘画仍按用户最终文字和实际选区执行。
            if target:plan['review_target']=target
            card=refs.pin(state,dict(box=plan['box'],attribute='局部重绘',value='延续边缘和笔触',exclude='选区外像素'),
                          base,key,fetch,bounds,lambda pic:save(app.store,pid,pic),string)
            local=dict(tool='image_gen.imagegen',label='局部重绘',mode='direct',references=[card['id']],revision_of=base)
            draft=propose(plan['prompt'],local,{})
            reply.update(native.issue(state,doc,plan['intent'],local,draft,string,request,fetch,read_card))
            tickets[request]['redraw']=plan
        elif op=='handoff':
            reply.update(refs.handoff(state,spec,fetch,read_card,string))
        elif op=='stage':
            raw=doc['requirement'] if requirement is None else requirement
            if 'idea' in spec:
                # 选中仅供宿主发现，只有明确借用才进入提示。原文直出保持逐字一致。
                idea=state.get('ideas',{}).get(string(spec['idea']))
                if not idea or spec.get('mode') not in ('assist','direct'):raise ValueError('请明确使用辅助模式或原文绑定模式。')
                # 归档关系与提示词分开。局部返工时旧构思不能盖过本轮纠正。
                if spec['mode']=='assist':
                    extra=string(spec['direction'],24000) if 'direction' in spec else ''
                    spec=dict(spec,direction=idea['direction']+('\n'+extra if extra else ''))
            if spec.get('mode')=='direct' and requirement is None:
                raise ValueError('原文绑定需要本次明确的绘图原文。')
            draft=propose(raw,native.feedback(spec,state,fetch,string),choices)
            if 'borrow' in spec:spec=borrow_sights(state,spec,fetch,lambda im:save(app.store,pid,im))
            reply.update(native.issue(state,doc,raw,spec,draft,string,request,fetch,read_card),chunk_bytes=native.CHUNK)
        elif op=='observe':
            reply['observation']=native.observe(state,base,spec,fetch,preview,string)
            reply['next']=native.next_steps(state,dict(base=base),string)
        elif op in ('separate','grade','stack'):
            before=fetch(string(base))
            out,meta=layers.operation(op,before,versions[base],spec,versions,read_card,save_card,bounds,vector,string)
            artifact,readback=save(app.store,pid,out)
            versions[key]=dict(artifact,**meta,parent=base,**compare(before,readback))
            reply.update(versions[key],version=key,current=key)
        elif op in ('capture','record','apply','letter','retype'):
            if op=='capture':
                out,meta=native.capture(db,app,pid,state,spec,key,string,load_image)
                plan=tickets[meta['ticket']].get('redraw')
                if plan:
                    # 回图晚于用户操作时仍使用下单时的底稿，不能抢占当前稿。
                    src=plan['base']
                    out,details=layers.finish_redraw(versions[src],fetch(src),out,plan,read_card,save_card,compare)
                    meta.update(details)
                    if plan.get('review_target'):meta['review_target']=plan['review_target']
            elif op=='record':
                name=spec.get('source')
                if name not in inputs:raise ValueError('只能使用本项目登记的原件。')
                src=inputs[name]
                p=Path(src['file'])
                if not p.is_absolute():p=app.store.file(pid,src['file'])
                if not p.resolve().is_relative_to(app.store.directory(pid).resolve()):raise ValueError('原件不属于本项目。')
                out=load_image(p,src['sha256'])
                meta=dict(source=name,source_sha256=src['sha256'],parent=None)
                if name.startswith('output:'):meta['label']='任务原图'
            elif op in ('letter','retype'):
                before=fetch(base)
                out,mask,meta=lettering(fetch,versions,base,spec)
            else:
                before=fetch(base)
                out,mask=modify(before,spec,fetch)
                meta=dict(parent=base,parameters={k:spec[k] for k in ('mask','box','rgb','target','protect','feather','blend','strength','shape') if k in spec})
            artifact,readback=save(app.store,pid,out)
            if op not in ('capture','record'):meta.update(compare(before,readback,mask))
            versions[key]=dict(artifact,**meta)
            # 已经有选稿时，晚到的新图只进候选。只有首张可自动成为当前预览。
            current=(state['current'] or key) if op=='capture' else key
            reply.update(versions[key],current=current,version=key)
        elif op=='select':
            fetch(base)
            reply['current']=base
        elif op=='remember':
            image=fetch(base)
            intent=spec.get('intent')
            if 'intent' in spec and intent not in ('keep','avoid','explore'):raise ValueError('请指定保留、避开或探索。')
            if 'box' in spec and not intent:raise ValueError('请先说明这处细节的取舍。')
            # 只保存显式选取的项目线索，不把 AI 的解释冒充用户认可或跨项目偏好。
            choices[key]=dict(base=base,attribute=string(spec.get('attribute')),value=string(spec.get('value'),2000),
                              exclude='' if intent and 'exclude' not in spec else string(spec.get('exclude'),2000),scope='project',human_confirmed=False)
            if intent:
                # 固定原始版本和选区，后续移动焦点不影响记录；不复制或上传原件。
                note=choices[key]
                note.update(intent=intent,sha256=versions[base]['sha256'])
                if 'box' in spec:note['box']=list(bounds(image,spec['box']))
                if any(value==note for k,value in choices.items() if k!=key):raise ValueError('该处取舍已经保存。')
            reply['choice']=key
        elif op=='forget':
            if not choices.pop(spec.get('choice'),None):raise ValueError('选择已撤回或不存在。')
        elif op=='export':
            reply.update(prepared)
        state.update(revision=reply['revision'],current=reply['current'])
        db.execute('INSERT OR REPLACE INTO genesis_work VALUES(?,?)',(pid,json.dumps(state,ensure_ascii=False)))
        reply=json.loads(json.dumps(reply))
        db.execute('INSERT INTO genesis_ops VALUES(?,?,?,?)',(pid,request,sig,json.dumps(reply)))
        if op=='capture':
            # 随宿主原件登记带回一次看图入口，预览不写进回执、不启动第二个模型。
            proof=preview(readback,dict(size=[810,810]))
            reply['inspection_image']=proof.pop('inspection_image')
            reply['look']=dict(proof,base=key,instruction='看过这张图后可用 observe 记录具体判断和 sights，或直接继续创作。')
        return reply


def present(app,project,state):
    # 复用原工作台媒体注册，不让本地候选自动获得交付通过状态。
    pid=project['id']
    with app.connection() as db:
        exists=db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='genesis_work'").fetchone()
        work=_load(db,pid) if exists else dict(revision=0,current=None,versions={},choices={})
    sources_here={k:v['sha256'] for k,v in sources(project).items()}
    # 自由项目尚未回图也显示真实状态，只传阶段和计数，不暴露提示和二进制分段。
    if project.get('api_plugin',{}).get('studio_only') or managed_image(project):
        pending=[t['status'] for t in work.get('tickets',{}).values() if not t.get('shelved') and t['status']!='captured']
        work['session']=dict(pending=len(pending),receiving=pending.count('receiving'))
        if managed_image(project):
            # 轮询只读，用户进入编辑时才创建独立底稿。原文件仍按项目目录及指纹校验。
            outputs=[]
            for name,file in output_sources(project).items():
                try:
                    path=Path(file['file'])
                    if not path.is_absolute():path=app.store.file(pid,file['file'])
                    if not path.is_file() or not path.resolve().is_relative_to(app.store.directory(pid).resolve()):continue
                    ref=app.register_file(path,expected_sha256=file['sha256'])
                except (OSError,ValueError):continue
                outputs.append(dict(source=name,preview=ref,deliverable_id=file.get('deliverable_id'),
                                    editable=path.suffix.lower()=='.png'))
            work['session'].update(managed=True,outputs=outputs)
    elif not sources_here and not work['versions'] and not work.get('ideas'):return
    # 不将原始指令、分段及工具参数送入工作台轮询。
    for item in work['versions'].values():
        if item.get('ticket') and not work['tickets'][item['ticket']].get('feedback_preview'):item['derived_from']=None
    work['redraws']={k:dict(base=v['redraw']['base'],status=v['status'],version=v.get('version'),
                              box=v['redraw']['box']) for k,v in work.get('tickets',{}).items()
                      if 'redraw' in v and not v.get('shelved')}
    work.pop('tickets',None)
    # 画廊只需要最近有效的取舍，避免把整个历史随每次轮询传到前端。
    if work.get('cuts'):work['screening']=native.screening(work)
    work.pop('cuts',None)
    for card in work.get('pins',{}).values():
        try:card['preview']=app.register_file(app.store.file(pid,card['file']),expected_sha256=card['sha256'])
        except (OSError,ValueError):continue
    state['genesis']=dict(work,sources=sources_here)
    layer_refs={}
    for index,(key,row) in enumerate(work['versions'].items(),1):
        # 浏览器只拿当前稿的对照名单，不开放宿主票据和任务队列接口。
        blind=native.blind_comparison(work['versions'],key,work.get('ideas',{}).get(row.get('idea'),{}))
        if blind:row['blind_comparison']=blind
        p=app.store.file(pid,row['file'])
        if not p.is_file():continue
        try:
            ref=app.register_file(p,expected_sha256=row['sha256'])
        except (OSError,ValueError):
            # 损坏版本保留元数据，不影响其他项目内容和原始画布。
            continue
        # 同一素材只注册一次，图层资源不能由浏览器指定文件路径。
        for layer in row.get('layers',[]):
            asset=layer['asset']
            try:
                if asset['sha256'] not in layer_refs:
                    layer_refs[asset['sha256']]=app.register_file(app.store.file(pid,asset['file']),expected_sha256=asset['sha256'])
                layer['preview']=layer_refs[asset['sha256']]
            except (ValueError,OSError):continue
        row['preview']=ref
        state['models'].append(dict(id=key,candidate_id=key,kind='external_preview',name=f'创世纪 V{index}'+(' · 当前' if work['current']==key else ''),
            input_current=work['current']==key,preview_file=ref,master_file=ref,accepted=False))

