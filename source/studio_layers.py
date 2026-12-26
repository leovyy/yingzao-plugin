"""本机对象识别、非破坏图层与限定区域回图；只引用当前项目的归档。"""
from functools import lru_cache
import base64
import hashlib
import io
import math
import uuid
import threading

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps

PARAMS = {
    'isolate':'base box points strokes feather scope target fine matte_floor',
    'separate':'base box points strokes feather sha256 label target scope fine matte_floor',
    'stack':'base layers',
    'directions':'base',
    'grade':'base choice',
    'redraw':'base box value feather subject focal_box regions group',
}
WRITES={'separate','stack','grade','redraw'}
HELP=('directions 在本机识别主体并返回三个可预览调色方案，grade 用 choice 应用。'
      'isolate 预览主体，可选 scope=whole 整体或 part 局部，可带 box、前景和排除点 points=[[x,y,1或0]]、修边 strokes；separate 携同样参数和 mask 的 sha256 拆层。可用 target 选择本项目同尺寸补底版本。isolate 和 separate 同传 fine=true 时，指定 target 用同机位干净底片精抠，不传 target 则在轮廓内估算底色分离细丝。matte_floor 取 0 至 96。'
      'stack 用 base 的 layers 列表按底到顶重排，每项 source 为该稿图层 id 或项目版本 id，坐标 x/y 是原像素中心，scale 为百分比。'
      'redraw 在独立项目用 base、box 或 subject 图层 id、value 原意建局部重绘草案。'
      '按审片建议的原框重绘时，可带 review_move.group。允许改写 value，回图的 review_target 保留核对目标和是否改写。换选区时移除 group。'
      '可传 regions 两张原图矩形联动重绘，此时 box 必须是两框的最小外接框，只发该裁片，回图限制在两框的并集。inspect.redraws 查看待办，'
      '核对意图与参考后 handoff 单次领取，receive、capture 自动生成选区保护的独立候选，不主动派发。')


def fields():
    txt={'type':'string'}
    num={'type':'number'}
    flag={'type':'boolean'}
    def objects(props,required,maxlen):
        return dict(type='array',maxItems=maxlen,items=dict(type='object',additionalProperties=False,
                    properties=props,required=required))
    def points(n):
        return dict(type='array',items=dict(type='array',items=dict(type='integer'),minItems=n,maxItems=n))
    return dict(regions=dict(points(4),minItems=2,description="只读试映每稿一个框，联动重绘恰好两个框。"),fine=flag,matte_floor=dict(type='integer',minimum=0,maximum=96),focal_box=dict(type='array',items=dict(type='integer'),minItems=4,maxItems=4),subject=txt,scope=dict(type='string',enum=['whole','part']),points=dict(points(3),maxItems=6),
                strokes=objects(dict(path=points(2),radius=num,keep=flag),['path','radius','keep'],96),
                layers=objects(dict(source=txt,name=txt,x=num,y=num,angle=num,scale=num,
                                    opacity=num,visible=flag,locked=flag,flip=flag,color=txt,tint=num),
                               ['source'],24))


def number(v,lo,hi):
    if type(v) not in (float,int) or not lo<=v<=hi:
        raise ValueError('图层或画笔参数超出范围。')
    return v


def png(pic):
    buf=io.BytesIO()
    pic.save(buf,'PNG')
    return base64.b64encode(buf.getvalue()).decode('ascii')


@lru_cache(maxsize=1)
def model():
    from efficient_sam import EfficientSam
    return EfficientSam()


def saliency(image):
    from cutout_engine import remove_background
    # 避免透明背景中的隐藏 RGB 对主体位置产生影响。
    bg=Image.new('RGB',image.size,(20,25,30))
    bg.paste(image,mask=image.getchannel('A'))
    return remove_background(bg)


def refine(mask,pts,auto,support=None):
    import cv2
    import numpy as np
    # 前景点指向的连通区域优先。多物体需要明确补点，擦除笔在这一步之后生效。
    n,ids,stats,_=cv2.connectedComponentsWithStats(np.asarray(mask),8)
    if n<2:return mask
    keep={int(ids[y,x]) for x,y,k in pts if k and ids[y,x]}
    if not keep:keep={1+int(np.argmax(stats[1:,4]))}
    if support is not None:
        # 只补回靠近主轮廓且在多个提示尺度下都出现的附属部分。噪点和分离的远景保持透明。
        main=np.isin(ids,list(keep))
        size=int(main.sum())
        reach=max(3,size**.5*.19)
        dist=cv2.distanceTransform((~main).astype('uint8'),cv2.DIST_L2,3)
        connected=np.bincount(ids[(dist<=reach)&support],minlength=n)
        for j in range(1,n):
            area=stats[j,4]
            if max(12,size*.0004)<=area<=size*.2 and connected[j]>=area*.52:keep.add(j)
    a=np.isin(ids,list(keep)).astype('uint8')*255
    if auto:return Image.fromarray(a)
    # 只修补掩膜内部的小孔，避开明确排除的位置。
    count,idx,st,_=cv2.connectedComponentsWithStats(255-a,8)
    excluded={int(idx[y,x]) for x,y,k in pts if not k}
    fill=(st[:,4]<max(16,np.count_nonzero(a)*.012))
    fill[0]=False
    for i in excluded:fill[i]=False
    fill[np.unique(np.concatenate([idx[0],idx[-1],idx[:,0],idx[:,-1]]))]=False
    a[fill[idx]]=255
    return Image.fromarray(a)


def _refocus(im,mask,pts,box,scale,bounds,vector):
    """用用户给的几何约束筛选整物和近景，不让全图显著性带走局部选区。"""
    import numpy as np
    import cv2
    def satisfied(candidate):
        return all(bool(candidate.getpixel((px,py)))==bool(k) for px,py,k in pts)
    def agree(a,b):
        return cv2.countNonZero(np.asarray(ImageChops.darker(a,b)))/max(1,cv2.countNonZero(np.asarray(a)))
    frame=box or mask.getbbox()
    if not frame:return mask,''
    x,y,r,b=frame
    size=max(r-x,b-y)
    # 整图主体必须被框住，且确实命中了用户点选的部分。排除点的优先级始终更高。
    if scale=='whole' and (not box or (r-x)*(b-y)>=.035*im.width*im.height):
        try:
            full=segment(im,{'feather':0},bounds,vector)[0]
        except ValueError:
            full=None
        if full is not None and satisfied(full):
            if box:
                clipped=Image.new('L',im.size);clipped.paste(full.crop(box),box)
                if agree(full,clipped)<.94:full=None
                else:full=clipped
            # 仅在具体部位属于整物时补回相邻的翼、鳍等结构。狭窄的框不扩到框外。
            if full and satisfied(full) and agree(mask,full)>=.78 and (not box or agree(full,mask)>=.38):
                return full,'整体校验'
    # 小目标在整图解码时可能仅剩几个采样点。围绕原图范围取带余量的近景，再约束回原图坐标。
    if size>=max(im.size)*.24 or size<4:return mask,''
    pad=max(8,round(size*.60))
    left=max(0,x-pad);top=max(0,y-pad);right=min(im.width,r+pad);bottom=min(im.height,b+pad)
    if any(k and not (left<=px<right and top<=py<bottom) for px,py,k in pts):return mask,''
    # 近景只增强细节，不使用这一步的结果再次触发自动识别。
    crop=im.crop((left,top,right,bottom))
    local=[(px-left,py-top,k) for px,py,k in pts if left<=px<right and top<=py<bottom]
    region=[x-left,y-top,r-left,b-top]
    if len(local)>4:return mask,''
    picture=crop.convert('RGB')
    picture.paste((0,0,0),mask=crop.getchannel('A').point([255]+[0]*255))
    sam=model()
    choices=sam.predict(sam.encode(picture),[(px,py) for px,py,_ in local],[k for _,_,k in local],region)
    for choice in choices:
        if choice['stability']<.45:continue
        crop_mask=Image.fromarray(choice['mask'].astype('uint8')*255).resize(crop.size,Image.Resampling.BILINEAR)
        if box:
            m=Image.new('L',crop.size);m.paste(crop_mask.crop(region),region);crop_mask=m
        fine=refine(crop_mask.point([0]*128+[255]*128),local,False)
        if not fine.getbbox():continue
        candidate=Image.new('L',im.size);candidate.paste(fine,(left,top))
        if satisfied(candidate) and agree(mask,candidate)>=.30 and agree(candidate,mask)>=.53:
            return candidate,'近景精修'
    return mask,''


_mattes={}
_cache_lock=threading.Lock()


def _consensus(variants,seed,rank):
    import numpy as np
    def overlap(first,second):
        return np.count_nonzero(first&second)/max(1,np.count_nonzero(first|second))
    # 各个提示框只投一票。自动显著图不一定完整，只有多种证据同时成立才换基准。
    primary=[max(batch,key=rank) for batch in variants]
    best=primary[0]
    def quality(c):
        hint=overlap(c['mask'],seed)
        return (rank(c)[0],.36*c['predicted_iou']+.33*c['stability']+.31*hint)
    alternate=max((c for batch in variants for c in batch),key=quality)
    if (quality(alternate)[0]>=quality(best)[0] and alternate['stability']>=.7 and
            (best['stability']<.62 or quality(alternate)[1]>quality(best)[1]+.10)):
        best=alternate
    anchor=best['mask']
    votes=np.zeros_like(anchor,dtype='uint8')
    count=0
    for batch,selected in zip(variants,primary):
        if any(candidate is best for candidate in batch):selected=best
        elif overlap(selected['mask'],anchor)<.76 or selected['stability']<.5:
            # 同一尺度的次选若更稳定、同样命中定位点，也能纠正背景串入。
            usable=[c for c in batch if rank(c)[0]>=rank(best)[0] and c['stability']>=.5 and overlap(c['mask'],anchor)>=.76]
            if not usable:continue
            selected=max(usable,key=quality)
        votes+=selected['mask']
        count+=1
    return best,votes,count


def _predict(im,pts,box,coords,labels,scope,bounds,vector):
    automatic=not box and not pts
    if automatic:
        # 先定位最显著的连通主体，用内部距离峰值提示 SAM，避免亮色轮廓割裂阴影。
        import numpy as np
        import cv2
        hint=refine(saliency(im).point([0]*128+[255]*128),[],True)
        a=hint.getbbox()
        if not a:raise ValueError('未找到主体，请框选。')
        x,y,r,b=a
        pad=max(3,round(max(r-x,b-y)*.055))
        box=(max(0,x-pad),max(0,y-pad),min(im.width,r+pad),min(im.height,b+pad))
        dist=cv2.distanceTransform(np.asarray(hint),cv2.DIST_L2,3)
        for _ in range(2):
            j,i=map(int,np.unravel_index(dist.argmax(),dist.shape))
            if dist[j,i]<1:break
            coords.append([i,j]);labels.append(1)
            cv2.circle(dist,(i,j),max(2,round(max(r-x,b-y)*.24)),0,-1)
        # 以显著区域外围的低置信背景约束边缘，减轻月弧、天空等相似纹理串入。
        if coords and b-y>40 and r-x>40:
            for fy in (.15,.85):
                px=int(x+(r-x)*.45);py=int(y+(b-y)*fy)
                if not hint.getpixel((px,py)):coords.append([px,py]);labels.append(0)
    if box or pts:
        if not box and 1 not in labels:raise ValueError('先点选要保留的主体。')
        subject=im.convert('RGB')
        subject.paste((0,0,0),mask=im.getchannel('A').point([255]+[0]*255))
        sam=model()
        embedding=sam.encode(subject)
        candidates=sam.predict(embedding,coords,labels,box)
        # 在多张预测中优先满足用户的正负点，再按模型质量排序。
        def rank(c):
            a=c['mask'];h,w=a.shape
            hits=sum(bool(a[int(y*h/im.height),int(x*w/im.width)])==bool(k)
                     for (x,y),k in zip(coords,labels))
            return hits,c['predicted_iou']+.1*c['stability']
        best=max(candidates,key=rank)
        if not automatic and pts:
            # 同一点可能既在整物上也在某一部件上。只在包含关系成立且所有标记都命中时切换尺度。
            import numpy as np
            anchor=best['mask']
            count=max(1,np.count_nonzero(anchor))
            nested=[]
            for option in candidates:
                if rank(option)[0]!=len(pts):continue
                other=option['mask'];area=np.count_nonzero(other)
                if not area:continue
                shared=np.count_nonzero(other&anchor)
                if scope=='part':
                    if (.006*count<=area<=.75*count and shared>=.84*area and option['stability']>=.50
                        and option['predicted_iou']>=max(.18,best['predicted_iou']-.36)):
                        nested.append(option)
                elif (count*1.12<=area<=count*3.2 and shared>=.92*count and option['stability']>=.70
                      and option['predicted_iou']>=max(.5,best['predicted_iou']-.1)):
                    nested.append(option)
            if nested:best=max(nested,key=rank)
        raw=Image.fromarray(best['mask'].astype('uint8')*255).resize(im.size,Image.Resampling.BILINEAR)
        support=None
        if automatic:
            # 先比较各尺度的独立结果，再选投票基准。首框不稳定时不能用它否决后面清晰的轮廓。
            variants=[candidates]
            for factor in (0,.025,.09,.135):
                gap=round(max(r-x,b-y)*factor)
                area=(max(0,x-gap),max(0,y-gap),min(im.width,r+gap),min(im.height,b+gap))
                if area!=box:variants.append(sam.predict(embedding,coords,labels,area))
            h,w=best['mask'].shape
            seed=cv2.resize(np.asarray(hint),(w,h),interpolation=cv2.INTER_NEAREST)>0
            best,votes,count=_consensus(variants,seed,rank)
            anchor=best['mask']
            raw=Image.fromarray(anchor.astype('uint8')*255).resize(im.size,Image.Resampling.BILINEAR)
            if count>=3:
                # 高共识像素可跨微小断缝衔接。紧靠核心的边缘使用过半投票，避免逐层膨胀。
                support=cv2.resize((votes>=count//2+1).astype('uint8'),im.size,interpolation=cv2.INTER_NEAREST)>0
                fused=(votes>=count//2+1)|((votes>=2)&anchor)
                raw=Image.fromarray(fused.astype('uint8')*255).resize(im.size,Image.Resampling.BILINEAR)
        method='U²-Net + EfficientSAM' if automatic else 'EfficientSAM'
    if box and not automatic:
        # 先约束候选范围，再判断连通域，避免框外的高分块抢走目标。
        region=Image.new('L',im.size);region.paste(raw.crop(box),box);raw=region
    mask=refine(raw.point([0]*128+[255]*128),pts,False,support)
    if automatic and support is not None:
        # 对反复出现却仍断开的细节追加内部点。只采纳高置信的局部修正，拒绝带进大片背景。
        arr=np.asarray(mask)
        n,ids,stats,_=cv2.connectedComponentsWithStats(arr,8)
        order=np.argsort(-stats[1:,4])+1
        if len(order)>1 and stats[order[1],4]>stats[order[0],4]*.002:
            extra=(ids==order[1]).astype('uint8')
            d=cv2.distanceTransform(extra,cv2.DIST_L2,3)
            py,px=map(int,np.unravel_index(d.argmax(),d.shape))
            newpts=coords[:2]+[[px,py]]+coords[2:3]
            labs=labels[:2]+[1]+labels[2:3]
            trial=sam.predict(embedding,newpts,labs,(x,y,r,b))[0]
            fresh=cv2.resize(trial['mask'].astype('uint8')*255,im.size)>=128
            if (trial['stability']>=.75 and trial['predicted_iou']>=best['predicted_iou']-.02
                and fresh[py,px] and np.count_nonzero(fresh&(arr>0))>.85*np.count_nonzero(fresh|(arr>0))):
                # 仅将附属区域周围的预测并入初稿，保留远端轮廓及细微笔触。
                reach=max(4,np.sqrt(stats[order[1],4])*.85)
                local=cv2.distanceTransform(1-extra,cv2.DIST_L2,3)<reach
                mask=Image.fromarray(np.where(local&fresh,255,arr).astype('uint8'))
    if not automatic:
        mask,detail=_refocus(im,mask,pts,box,scope,bounds,vector)
        if detail:method+=' · '+detail
    return mask,method


def segment(im,spec,bounds,vector,*,image_sha=None):
    scope=spec.get('scope','whole')
    if scope not in ('whole','part'):raise ValueError('请选择整体或局部。')
    pts=spec.get('points',[])
    box=bounds(im,spec['box']) if 'box' in spec else None
    if not isinstance(pts,list) or len(pts)>(4 if box else 6):
        raise ValueError('有框最多补 4 点，无框最多 6 点。')
    coords=[];labels=[]
    for item in pts:
        x,y,k=vector(item,3,max(im.size))
        if x>=im.width or y>=im.height or k>1:raise ValueError('标记点无效。')
        coords.append((x,y));labels.append(k)
    # 只在进程内缓存最近几张二值轮廓。跨版本或坐标变更时失效，绝不复用画笔、羽化或透明度。
    key=(image_sha,im.size,tuple(box or ()),tuple(coords),tuple(labels),scope)
    cached=None
    if image_sha:
        with _cache_lock:cached=_mattes.get(key)
    if cached:
        pixels,method=cached
        mask=Image.frombytes('1',im.size,pixels).convert('L')
    else:
        mask,method=_predict(im,pts,box,coords,labels,scope,bounds,vector)
        if image_sha:
            packed=mask.convert('1',dither=Image.Dither.NONE).tobytes()
            with _cache_lock:
                if len(_mattes)>=4 and key not in _mattes:_mattes.pop(next(iter(_mattes)))
                _mattes[key]=(packed,method)
    return _finish_mask(mask,im,method,spec,box,vector)


def _finish_mask(mask,im,method,spec,box,vector):
    # 人工画笔最后落笔，不能被二次识别或自动扩展覆盖。
    strokes=spec.get('strokes',[])
    if not isinstance(strokes,list) or len(strokes)>96:raise ValueError('每次拆层最多 96 笔。')
    if sum(len(st.get('path',[])) for st in strokes if isinstance(st,dict) and isinstance(st.get('path'),list))>12000:
        raise ValueError('修边笔迹过长，请先分离。')
    pen=ImageDraw.Draw(mask)
    for stroke in strokes:
        if not isinstance(stroke,dict) or set(stroke)!={'keep','radius','path'} or type(stroke['keep']) is not bool:
            raise ValueError('请指定保留或擦除画笔。')
        r=round(number(stroke['radius'],1,250))
        road=stroke['path']
        if not isinstance(road,list) or not 1<=len(road)<=1024:raise ValueError('笔迹长度无效。')
        path=[vector(p,2,max(im.size)) for p in road]
        if any(x>=im.width or y>=im.height for x,y in path):raise ValueError('笔迹超出图像。')
        c=255 if stroke['keep'] else 0
        pen.line(path,fill=c,width=r*2,joint='curve')
        for x,y in [path[0],path[-1]]:pen.ellipse((x-r,y-r,x+r,y+r),fill=c)
    radius=number(spec.get('feather',1),0,128)
    if radius:mask=mask.filter(ImageFilter.GaussianBlur(radius))
    if box:
        limited=Image.new('L',im.size);limited.paste(mask.crop(box),box);mask=limited
    mask=ImageChops.multiply(mask,im.getchannel('A').point([0]+[255]*255))
    if not mask.getbbox():raise ValueError('未找到主体，换一个前景点或框选范围。')
    return mask,method,hashlib.sha256(mask.tobytes()).hexdigest()


def _estimate_plate(im,row,spec,bounds,vector):
    """没有干净底片时，从语义轮廓附近的背景估算底色，只供本次分离使用。"""
    import cv2
    import numpy as np
    if im.getchannel('A').getextrema()[0]!=255:
        raise ValueError('已有透明通道，请使用普通分离保留原透明度。')
    if type(spec.get('matte_floor',7))!=int or not 0<=spec.get('matte_floor',7)<=96:
        raise ValueError('去杂色阈值应在 0 到 96 之间。')
    # 模型只负责限定候选范围。局部修边需要参与底色采样，擦去的背景不能随主体移动。
    hard,method,_=segment(im,{**spec,'feather':0},bounds,vector,image_sha=row['sha256'])
    x,y,r,b=hard.getbbox()
    if (r-x)*(b-y)>16000000:
        raise ValueError('局部范围较大，请框选需要精抠的部分。')
    pad=32
    frame=(max(0,x-pad),max(0,y-pad),min(im.width,r+pad),min(im.height,b+pad))
    hole=hard.crop(frame)
    rgb=im.crop(frame).convert('RGB')
    # 细小目标按原像素估算，大图限制补底计算量。始终回原图计算颜色差，避免细丝二次缩放。
    thumb=rgb.copy()
    thumb.thumbnail((960,960),Image.Resampling.BOX)
    cut=hole if hole.size==thumb.size else hole.resize(thumb.size,Image.Resampling.BOX)
    holes=(np.asarray(cut)>0).astype('uint8')
    if not holes.any() or holes.all():
        raise ValueError('可采样的背景不足，请缩小范围或选择干净底片。')
    estimate=Image.fromarray(cv2.inpaint(np.asarray(thumb),holes,3,cv2.INPAINT_NS))
    if estimate.size!=rgb.size:estimate=estimate.resize(rgb.size,Image.Resampling.BICUBIC)
    bg=im.copy()
    bg.paste(estimate,frame,hole)
    # 不把仅凭相邻像素估算出的颜色标记成真实底片。其指纹参与预览与保存的一致性检查。
    prior={'sha256':'estimated-v1-'+hashlib.sha256(bg.crop((x,y,r,b)).tobytes()).hexdigest()}
    local={'matte_floor':7,**spec,'points':[]}
    mask,_,sha=_plate_mask(im,bg,row,prior,local,bounds,vector,estimated=True)
    return bg,mask,method+' · 无底片精抠',sha


def _plate_mask(im,bg,row,plate,spec,bounds,vector,*,estimated=False):
    """以同机位干净底片估算透明度，保留细丝之间的空隙。不改变通用分割缓存。"""
    import numpy as np
    import cv2
    noise=spec.get('matte_floor',16)
    if type(noise)!=int or not 0<=noise<=96:raise ValueError('去杂色阈值应在 0 到 96 之间。')
    if spec.get('scope','whole') not in ('whole','part'):raise ValueError('请选择整体或局部。')
    box=bounds(im,spec['box']) if 'box' in spec else None
    if bg.size!=im.size or im.getchannel('A').getextrema()[0]!=255 or bg.getchannel('A').getextrema()[0]!=255:
        raise ValueError('底片精抠需要同尺寸的不透明原图和底片。已有透明素材请使用普通分离。')
    diff=ImageChops.difference(im,bg)
    delta=ImageChops.lighter(ImageChops.lighter(diff.getchannel(0),diff.getchannel(1)),diff.getchannel(2))
    del diff
    # 拒绝不同镜头，避免把大面积背景当成新物件。手动框选也不会允许改写整图。
    if not estimated and sum(delta.histogram()[:9])<im.width*im.height*.35:
        raise ValueError('底片和当前画面对不齐，请选同机位、添加主体前的版本。')
    frame=box or delta.getbbox()
    if not frame:
        if estimated:raise ValueError('轮廓内色差太小，请切回普通分离。')
        raise ValueError('两幅画没有可提取的差异。')
    crop=delta.crop(frame)
    zone=crop.point([0]*(noise+1)+[255]*(255-noise)).getbbox()
    if not zone:
        if estimated:raise ValueError('轮廓内色差太小，请降低去杂色或切回普通分离。')
        raise ValueError('没有可辨的新增细节，试试降低去杂色阈值或换一张底片。')
    # 只在差异窗口分配数组，避免为整张大画同时保留多个浮点缓冲。
    x,y=frame[:2]
    area=(x+zone[0],y+zone[1],x+zone[2],y+zone[3])
    d=np.asarray(crop.crop(zone))
    if d.size>16000000:raise ValueError('差异范围较大，请先框出目标区域。')
    hist=np.bincount(d.ravel(),minlength=256)
    total=int(hist[noise+1:].sum())
    peak=max(noise+24,min(210,int(np.searchsorted(np.cumsum(hist),d.size-.07*total))))
    alpha=np.clip((np.arange(256)-noise)/(peak-noise),0,1)**.82
    matte=np.rint(alpha*255).astype('uint8')[d]
    if total>64 and noise:
        # 只在强信号颜色方向高度一致时抑制不相关的弱变化；黑色主体、深浅混合以及彩色毛发都不预设色相。
        if d.size<=4000000:
            off=np.subtract(np.asarray(im.crop(area))[:,:,:3],np.asarray(bg.crop(area))[:,:,:3],dtype='float32')
            samples=off[d>=peak]
            if len(samples)>=20:
                unit=samples/np.maximum(np.linalg.norm(samples,axis=1,keepdims=True),1)
                axis=unit.mean(axis=0)
                concentration=np.linalg.norm(axis)
                if concentration>.9:
                    cosine=(off@(axis/concentration))/np.maximum(np.linalg.norm(off,axis=2),1)
                    affinity=np.clip((cosine-.32)/.5,0,1)
                    # 高反差信号保留本色，接近背景的颜色偏差则按一致性降权。
                    weight=np.maximum(affinity,np.clip((d.astype('float32')-noise*3)/max(1,peak-noise*3),0,1))
                    matte=np.rint(matte*weight).astype('uint8')
            del off
        # 允许细线中断数像素，同时排除与主物件完全无关的零星背景闪烁。
        core=cv2.dilate((matte>0).astype('uint8'),np.ones((5,5),np.uint8))
        n,groups=cv2.connectedComponents(core,connectivity=8)
        strong=np.bincount(groups[matte>=30],minlength=n)
        strong[0]=0
        if strong.max()>=3:
            limit=max(2,round(strong.max()*.018)) if strong.max()>=.60*strong.sum() else 2
            matte[strong[groups]<limit]=0
    mask=Image.new('L',im.size)
    mask.paste(Image.fromarray(matte),area)
    # 只有显式点选才叠加语义范围。绘制的矩形和补擦笔仍是最终约束。
    points=spec.get('points',[])
    if not isinstance(points,list):raise ValueError('标记点无效。')
    if points:
        contour,_,_=segment(im,dict(spec,strokes=[],feather=0),bounds,vector,image_sha=row['sha256'])
        mask=ImageChops.multiply(mask,contour)
    mask,engine,_=_finish_mask(mask,im,'底片精抠',{'feather':0,**spec},box,vector)
    # 逐通道算出当前颜色可以在真实底片上复原的最小透明度。不靠改暗补底来藏色差，
    # 否则物件一移开，原位会残留彩边。±127 是整数合成四舍五入允许的误差。
    x,y,r,b=mask.getbbox()
    for top in range(y,b,128):
        band=(x,top,r,min(top+128,b))
        active=np.asarray(mask.crop(band),dtype='int32')
        if not active.any():continue
        src=np.asarray(im.crop(band),dtype='int32')[:,:,:3]
        old=np.asarray(bg.crop(band),dtype='int32')[:,:,:3]
        divisor=np.maximum(1,np.where(src>old,255-old,old))
        limit=((np.abs(src-old)*255-127+divisor-1)//divisor).max(axis=2)
        exact=np.where(active>0,np.maximum(active,limit),0)
        mask.paste(Image.fromarray(exact.astype('uint8')),band)
    sha=hashlib.sha256(mask.tobytes()).hexdigest()
    # 同一张蒙版在不同底片上反求的边缘颜色也不同，所以绑定底片和母稿指纹。
    return mask,engine,hashlib.sha256(('plate-v1:'+row['sha256']+':'+plate['sha256']+':'+sha).encode()).hexdigest()


def _unmix(im,bg,mask):
    """从真实或估算的底色反推前景。补底只写所用背景，叠回原位后另验像素。"""
    import numpy as np
    rect=mask.getbbox()
    x,y,r,b=rect
    part=Image.new('RGBA',(r-x,b-y))
    patch=Image.new('RGBA',part.size)
    for top in range(y,b,128):
        band=(x,top,r,min(b,top+128))
        a=np.asarray(mask.crop(band),dtype='int32')[:,:,None]
        src=np.asarray(im.crop(band),dtype='int32')[:,:,:3]
        old=np.asarray(bg.crop(band),dtype='int32')[:,:,:3]
        fg=np.clip(old+((src-old)*255+a//2)//np.maximum(1,a),0,255)
        for image,rgb,opacity in ((part,fg,a),(patch,old,(a>0)*255)):
            rgba=np.concatenate((np.where(a>0,rgb,0),opacity),axis=2).astype('uint8')
            image.paste(Image.fromarray(rgba),(0,top-y))
    return part,rect,patch


def cut(im,mask):
    rect=mask.getbbox()
    part=im.crop(rect)
    part.putalpha(ImageChops.multiply(part.getchannel('A'),mask.crop(rect)))
    part.paste((0,0,0,0),mask=part.getchannel('A').point([255]+[0]*255))
    return part,rect


def plate(im,mask):
    import cv2
    import numpy as np
    # 补底只写被移走的区域。已有透明底直接挖空，复杂背景可再交由宿主重绘。
    if im.getchannel('A').getextrema()[0]<255:
        fill=Image.new('RGBA',im.size)
    else:
        small=im.convert('RGB');small.thumbnail((960,960))
        hole=mask.point([0]+[255]*255).resize(small.size,Image.Resampling.BOX)
        m=cv2.dilate(np.asarray(hole),np.ones((5,5),np.uint8))
        if not (m==0).any():return Image.new('RGBA',im.size)
        filled=cv2.inpaint(np.asarray(small),m,4,cv2.INPAINT_TELEA)
        fill=Image.fromarray(filled).resize(im.size,Image.Resampling.BICUBIC).convert('RGBA')
    return Image.composite(fill,im,mask.point([0]*128+[255]*128))


def layer(card,name,x,y,**attrs):
    return dict(id=uuid.uuid4().hex,asset={k:card[k] for k in ('file','sha256','size')},
                name=name,x=x,y=y,angle=0,opacity=100,scale=100,visible=True,locked=False,
                flip=False,color='#ff9561',tint=0)|attrs


def stack_for(row):
    w,h=row['size']
    # 每次派生都复制图层描述。追加新对象不得改变父稿的层数或顺序。
    return [dict(item) for item in row.get('layers',[])] or [layer(row,'原始画面',w/2,h/2,id='original',locked=True)]


def fresh_layers(row,versions,layers,string):
    import re
    if not isinstance(layers,list) or not 1<=len(layers)<=24:raise ValueError('请保留 1 至 24 个图层。')
    w,h=row['size']
    known={l['id']:l for l in stack_for(row)}
    items=[]
    for spec in layers:
        if not isinstance(spec,dict) or set(spec)-set(fields()['layers']['items']['properties']):
            raise ValueError('图层字段无效。')
        ref=string(spec.get('source'))
        if ref in known:src=known[ref]
        elif ref in versions:src=layer(versions[ref],'导入作品',w/2,h/2)
        else:raise ValueError('图层来源不属于当前版本或项目。')
        item=dict(src,**{k:v for k,v in spec.items() if k!='source'})
        if any(prev['id']==item['id'] for prev in items):item['id']=uuid.uuid4().hex
        string(item['name'],48)
        if not re.fullmatch(r'#[0-9a-fA-F]{6}',string(item['color'])):raise ValueError('颜色无效。')
        for field,a,b in [('x',-w,w*2),('y',-h,h*2),('scale',1,400),('opacity',0,100),('tint',0,100),('angle',-360,360)]:
            number(item[field],a,b)
        if any(type(item[k]) is not bool for k in ('visible','locked','flip')):raise ValueError('图层状态无效。')
        items.append(item)
    return items


def draw_layer(item,pic,size):
    from PIL import ImageColor
    if item['tint']:
        rgb=ImageColor.getrgb(item['color'])
        dyed=ImageOps.colorize(pic.convert('L'),(0,0,0),(255,255,255),mid=rgb).convert('RGBA')
        dyed.putalpha(pic.getchannel('A'))
        pic=Image.blend(pic,dyed,item['tint']/100)
    if item['flip']:pic=ImageOps.mirror(pic)
    if item['opacity']!=100:
        pic=pic.copy();pic.putalpha(pic.getchannel('A').point(lambda x:x*item['opacity']/100))
    # 逆向采样到固定画布，避免将高倍率的超大对象整张展开。
    x,y=item['x'],item['y']
    r=math.radians(item['angle']);scale=100/item['scale']
    a,b=math.cos(r)*scale,math.sin(r)*scale
    if r==0 and scale==1 and x==pic.width/2 and y==pic.height/2 and pic.size==size:return pic
    if r==0 and scale==1 and (x-pic.width/2)%1==0 and (y-pic.height/2)%1==0:
        frame=Image.new('RGBA',size);frame.paste(pic,(int(x-pic.width/2),int(y-pic.height/2)));return frame
    return pic.transform(size,Image.Transform.AFFINE,
        (a,b,pic.width/2-a*x-b*y,-b,a,pic.height/2+b*x-a*y),Image.Resampling.BICUBIC)


def _paint_extent(versions,spec,rect):
    """找到这件新增物跨多次局部重绘的已核验范围。手工指定的选区或排除笔绝不扩展。"""
    if any(spec.get(k) for k in ('box','points','strokes')):return None
    key=spec.get('base')
    seen=set()
    x,y,r,b=rect
    while key!=spec.get('target'):
        v=versions.get(key) or {}
        if key in seen or not v.get('parent') or not v.get('paint_box') or v.get('outside_changed')!=0:return None
        seen.add(key)
        l,t,u,d=v['paint_box']
        shared=max(0,min(u,rect[2])-max(rect[0],l))*max(0,min(d,rect[3])-max(rect[1],t))
        if shared<.38*min((rect[2]-rect[0])*(rect[3]-rect[1]),(u-l)*(d-t)):return None
        x,y,r,b=min(l,x),min(t,y),max(r,u),max(b,d)
        key=v['parent']
    return (x,y,r,b) if seen else None


def _backing(item,items,pic,read):
    # 主体在原位时，只在半透明笔触下垫原底色；移开或隐藏后，光晕一起还原到此前的同机位底片。
    cover=item.get('cover')
    if not cover:return pic
    obj=next((v for v in items if v['id']==cover['id']),None)
    if (not obj or not obj['visible'] or obj['x']!=cover['x'] or obj['y']!=cover['y']
            or obj['scale']!=100 or obj['angle'] or obj['flip'] or obj['opacity']<100):
        return pic
    fg=read(obj['asset'])[1]
    active=Image.new('L',pic.size)
    active.paste(fg.getchannel('A').point([0]+[255]*255),tuple(cover['offset']))
    pic=pic.copy();pic.putalpha(active)
    return pic


def render(items,size,read):
    out=None
    for item in items:
        if not item['visible']:continue
        frame=draw_layer(item,_backing(item,items,read(item['asset'])[1],read),size)
        out=frame if out is None else Image.alpha_composite(out,frame)
    return out if out is not None else Image.new('RGBA',size)


def suggestions(im):
    # 前景由本地神经网络推断。根据前景明度、重心和负空间提供可直接应用的试色与构图建议。
    small=im.copy();small.thumbnail((420,260))
    try:mask=saliency(small)
    except ValueError as exc:
        if '未找到' not in str(exc):raise
        mask=Image.new('L',small.size,0)
    import numpy as np
    mask=ImageChops.multiply(mask,small.getchannel('A'))
    values=np.asarray(mask,dtype=float)
    if values.sum()<1:raise ValueError('主体不明确，请点选或框选。')
    center=(values.sum(axis=0)*np.arange(small.width)).sum()/values.sum()/small.width
    side='左' if center>.5 else '右'
    light=round((np.asarray(small.convert('L'))*values).sum()/values.sum()/2.55)
    styles=[('ember','余烬','主体亮度约 %d%%，让暖光从暗部透出。'%light, '把最亮处化成风吹过的金箔，保留物体轮廓与暗处纹理。'),
            ('night','蓝调时刻','压暗背景，保留主体的银白高光。','把背景改成将亮未亮的深蓝时刻，保留主体轮廓，在远处留一束薄光。'),
            ('paper','银盐','让色彩退场，用明暗拉开空间。','改为银盐相纸上的手工版画，主体边缘保留一处朱红。')]
    result=[]
    for key,title,why,direction in styles:
        proof=grade(small,key,mask)
        result.append(dict(choice=key,title=title,why=why,direction=direction,preview=png(proof)))
    return dict(engine='U²-Net',options=result,focus=round(center*100),
                suggestion=f'主体重心在画幅 {round(center*100)}% 处。试着让{side}侧留白回应主体。')


def grade(im,key,mask=None):
    if key not in ('ember','night','paper'):raise ValueError('未知的试色方案。')
    if mask is None:
        small=im.copy();small.thumbnail((420,260))
        mask=saliency(small).resize(im.size,Image.Resampling.BILINEAR)
    # 只用蒙版控制力度，保留原图透明度。
    ink,mid,white={'ember':('#100e20','#c56445','#fff2bd'),
                   'night':('#030623','#235881','#ccf3ff'),
                   'paper':('#161824','#85827e','#fff4dd')}[key]
    toned=ImageOps.colorize(im.convert('L'),ink,white,mid=mid)
    if key=='night':mask=ImageOps.invert(mask)
    mix=mask.point(lambda x:(190+x*.24) if key=='paper' else (75+x*.52))
    out=Image.composite(toned,im.convert('RGB'),mix)
    out.putalpha(im.getchannel('A'))
    return out


def operation(op,im,row,spec,versions,read,save,bounds,vector,string):
    if op=='directions':return suggestions(im)
    if op=='stack':
        items=fresh_layers(row,versions,spec.get('layers'),string)
        return render(items,im.size,read),dict(layers=items,label='图层合成')
    items=stack_for(row)
    if op in ('separate','isolate'):
        fine=spec.get('fine',False)
        if type(fine) is not bool or not fine and 'matte_floor' in spec:
            raise ValueError('去杂色仅在精抠时有效。')
        target=None
        if 'target' in spec:
            target=string(spec.get('target'))
            if target not in versions or versions[target]['size']!=row['size'] or versions[target]['sha256']==row['sha256']:
                raise ValueError('请选择本项目另一张同尺寸的干净底片。')
            bg=read(versions[target])[1]
        if fine:
            if target is None:
                bg,mask,engine,sha=_estimate_plate(im,row,spec,bounds,vector)
            else:
                mask,engine,sha=_plate_mask(im,bg,row,versions[target],spec,bounds,vector)
            part,rect,patch=_unmix(im,bg,mask)
        else:
            mask,engine,sha=segment(im,spec,bounds,vector,image_sha=row.get('sha256'))
            part,rect=cut(im,mask)
        if op=='isolate':
            # 预览只返回透明主体，不在版本库制造试点碎片。
            part.thumbnail((1440,1080))
            return dict(sha256=sha,box=list(rect),cutout=png(part),engine=engine)
        if spec.get('sha256')!=sha:raise ValueError('蒙版已变化，请重新预览。')
        name=string(spec.get('label','主体'),48)
        # 指定底片时仅从同尺寸版本取图，保留该分支的全部图层；未指定时使用本机快速修复。
        if target is not None or fine:
            x,y,r,b=rect
            subject=layer(save(part),name,(x+r)/2,(y+b)/2)
            if fine:
                scope=_paint_extent(versions,spec,rect) if target is not None else None
                if scope:
                    # 关联关系只写入服务端的图层描述。网页不能指定其他底片文件。
                    l,t,u,d=scope
                    cover=dict(id=subject['id'],x=subject['x'],y=subject['y'],offset=[x-l,y-t])
                    items.append(layer(save(bg.crop(scope)),'补底 · 精抠',(l+u)/2,(t+d)/2,locked=True,cover=cover))
                else:
                    # 局部估算只替换蒙版覆盖的像素，保留丝间空隙和下方已有图层。
                    label='补底 · 精抠' if target is not None else '补底 · 估算'
                    items.append(layer(save(patch),label,(x+r)/2,(y+b)/2,locked=True))
            elif versions[target].get('parent')==spec.get('base') and versions[target].get('paint_box'):
                # 重绘候选已验证框外不变，仅接入其最后一层，避免覆盖下层灯塔等可编辑对象。
                items.append(dict(versions[target]['layers'][-1],name='补底 · 重绘',locked=True))
            else:
                items.append(layer(versions[target],'补底 · 作品',im.width/2,im.height/2,locked=True))
            items.append(subject)
            if len(items)>24:raise ValueError('图层已满。')
            result=render(items,im.size,read)
            if fine and result.tobytes()!=im.tobytes():
                raise ValueError('分离后原位重合未通过校验，已保留上一版。')
            return result,dict(layers=items,label='分离 · '+name,engine=engine,mask_sha256=sha,plate=target)
        bg=plate(im,mask)
        x,y,r,b=rect
        # 覆盖旧位置的修补与主体分层。原版底图留在下层供独立恢复。
        patch=bg.crop(rect)
        patch.putalpha(ImageChops.multiply(patch.getchannel('A'),mask.crop(rect).point([0]*128+[255]*128)))
        if im.getchannel('A').getextrema()[0]<255 or not patch.getchannel('A').getbbox():
            items=[dict(item,visible=False) for item in items]
            items.append(layer(save(bg),'透明底',im.width/2,im.height/2,locked=True))
        else:
            items.append(layer(save(patch),'补底 · 本机修复',(x+r)/2,(y+b)/2,locked=True))
        items.append(layer(save(part),name,(x+r)/2,(y+b)/2))
        if len(items)>24:raise ValueError('图层已满，请先移除无用图层。')
        return render(items,im.size,read),dict(layers=items,label='分离 · '+name,engine=engine,mask_sha256=sha)
    if op=='grade':
        key=spec.get('choice')
        out=grade(im,key)
        title={'ember':'余烬','night':'蓝调时刻','paper':'银盐'}[key]
        items.append(layer(save(out),title,im.width/2,im.height/2))
        if len(items)>24:raise ValueError('图层已满。')
        return out,dict(layers=items,label=title)


def redraw_plan(im,row,spec,bounds,read,string,save):
    text=string(spec.get('value'),2400)
    if ('box' in spec)==('subject' in spec):raise ValueError('请指定一个对象或重绘框。')
    # 两处可以共享光影与上下文，但中间区域只是参考，绝不允许整张包围框被覆盖。
    paired='regions' in spec
    if paired and ('subject' in spec or 'focal_box' in spec):
        raise ValueError('双区只能与明确的外接框一起使用。')
    if 'subject' in spec:
        item=next((l for l in stack_for(row) if l['id']==spec['subject'] and l['visible']),None)
        if not item:raise ValueError('请选择可见图层。')
        mask=draw_layer(item,read(item['asset'])[1],im.size).getchannel('A')
        rect=mask.getbbox()
        if not rect:raise ValueError('图层不可见。')
        mask=mask.crop(rect)
    else:
        rect=bounds(im,spec['box'])
        mask=Image.new('L',(rect[2]-rect[0],rect[3]-rect[1]),255)
    if paired:
        regions=spec['regions']
        if not isinstance(regions,list) or len(regions)!=2:
            raise ValueError('联动重绘仅接受两个选区。')
        one,two=[bounds(im,region) for region in regions]
        if any(min(r-x,b-y)<8 for x,y,r,b in (one,two)):
            raise ValueError('每个选区宽高至少 8 像素。')
        outer=(min(one[0],two[0]),min(one[1],two[1]),max(one[2],two[2]),max(one[3],two[3]))
        if outer!=tuple(rect) or outer in (one,two):
            raise ValueError('外接框不匹配，或一框已包含另一框，请改用单区。')
        mask.paste(0,(0,0,*mask.size))
        for x,y,r,b in (one,two):
            mask.paste(255,(x-rect[0],y-rect[1],r-rect[0],b-rect[1]))
    if min(mask.size)<8:raise ValueError('重绘区域每边至少 8 像素。')
    if len(stack_for(row))>=24:raise ValueError('请先为回图留一个图层。')
    radius=round(number(spec.get('feather',8),0,128))
    if radius:
        # 在选区内部衰减，任何羽化半径都不能向框外扩散。
        import cv2
        import numpy as np
        d=cv2.distanceTransform(np.pad(np.asarray(mask),1),cv2.DIST_L2,3)[1:-1,1:-1]
        # 两处尺度悬殊时，按小区限制羽化半径，避免微小高光被整片消隐。
        span=min(min(r-x,b-y) for x,y,r,b in (one,two)) if paired else min(mask.size)
        k=min(radius,max(1,span//4))
        edge=Image.fromarray((np.clip((d-.9)/k,0,1)*255).astype('uint8'))
        mask=ImageChops.multiply(mask,edge)
    if not mask.getbbox():raise ValueError('选区太细，请减小羽化。')
    # 用户描述在整图里定位，图像工具看见的是局部裁片。把两套坐标明确分开，避免“小”被缩小两次。
    placement=''
    if paired:
        def span_box(item):
            x,y,r,b=item
            return (f'横向 {(x-rect[0])/mask.width:.1%} 到 {(r-rect[0])/mask.width:.1%}、'
                    f'纵向 {(y-rect[1])/mask.height:.1%} 到 {(b-rect[1])/mask.height:.1%}')
        placement=(f'本次联动修改两处。按裁片左上角为原点，第一处{span_box(one)}，第二处{span_box(two)}。'
                   '两处以外只是上下文，保留原画位置与细节，不画方框和标记，返回一张完整裁片。')
    if 'focal_box' in spec:
        if 'box' not in spec:raise ValueError('目标范围仅用于矩形选区。')
        a,b,c,d=bounds(im,spec['focal_box'])
        if not (rect[0]<=a<c<=rect[2] and rect[1]<=b<d<=rect[3]):raise ValueError('目标不能超过选区。')
        # 原文保留全图比例，同时明确换算到实际送入模型的裁片，局部细长附件可以超出主体框。
        placement=(f'若原文给出占比，下面是指定部位按整画尺寸换算后的实际大小，请勿再次缩小。'
                   f'该部位宽约为参考图宽的 {(c-a)/mask.width:.0%}，高约为参考图高的 {(d-b)/mask.height:.0%}。'
                   f'画面中要改变的部分在本裁片内约占横向 {(a-rect[0])/mask.width:.0%} 至 {(c-rect[0])/mask.width:.0%}、'
                   f'纵向 {(b-rect[1])/mask.height:.0%} 至 {(d-rect[1])/mask.height:.0%}。这是主体或指定尺寸部位的外接范围，附属细节可自然延伸，裁片四边留作衔接。')
    prompt=(f'局部重绘。参考图是 {im.width}×{im.height} 整画中单独裁出的 {mask.width}×{mask.height} 区域，'
            '保持该裁片的宽高比、原有镜头、笔触和光向。只返回这块完整区域，四边与原色自然相接。'
            '未注明时方位和大小相对整幅作品，明确说裁片时以当前参考图为准。作为定位参照的景物可能在画外，不要补画这些地标。'
            +placement+'缩回裁片原像素尺寸时仍应读得出要求的变化。去AI感，遵循原文的审美和保护要求。\n'+text)
    return dict(box=list(rect),mask=save(mask.convert('RGBA')),intent=text,prompt=prompt,
                **({'regions':[list(one),list(two)]} if paired else {}))


def _impact(before,after):
    # 统计落回画布后的通道差异。提醒用户检查过淡的细节，不打审美分、不自动再花一次额度。
    channels=ImageChops.difference(before,after).split()
    strongest=channels[0]
    for channel in channels[1:]:strongest=ImageChops.lighter(strongest,channel)
    area=before.width*before.height
    visible=sum(strongest.histogram()[21:])
    peak=strongest.getextrema()[1]
    return dict(peak=peak,over20=visible,subtle=peak<=20 or visible<max(4,area*.001))


def finish_redraw(row,im,generated,plan,read,save,compare):
    # 原图永久归档，回图按原坐标贴回，禁止覆盖画布其余部分。
    rect=plan['box']
    x,y,r,b=rect
    mask=read(plan['mask'])[1].getchannel('R')
    if mask.size!=(r-x,b-y):raise ValueError('回图范围不匹配。')
    regions=plan.get('regions')
    if regions is not None:
        # 读取回执后重新校验并集，即使合法的蒙版文件被错误关联也不能放行保护区。
        envelope=Image.new('L',mask.size)
        for l,t,right,bottom in regions:
            if not (x<=l<right<=r and y<=t<bottom<=b):raise ValueError('联动选区超出回图范围。')
            envelope.paste(255,(l-x,t-y,right-x,bottom-y))
        if len(regions)!=2 or ImageChops.subtract(mask,envelope).getbbox():
            raise ValueError('联动保护区校验失败。')
    part=ImageOps.fit(generated,mask.size,method=Image.Resampling.LANCZOS)
    part.putalpha(ImageChops.multiply(part.getchannel('A'),mask))
    layerdata=layer(save(part),'局部重绘',(x+r)/2,(y+b)/2)
    allowed=Image.new('L',im.size);allowed.paste(mask,rect)
    out=im.copy();out.alpha_composite(part,(x,y))
    result=compare(im,out,allowed)
    if regions is not None:
        # 分列落回的实际变化。两个框可能相交，这两个数值不可相加当作总数。
        result['paint_regions']=regions
        result['region_changes']=[compare(im.crop(t),out.crop(t))['changed'] for t in regions]
    return out,dict(result,layers=stack_for(row)+[layerdata],parent=plan['base'],
                    derived_from=plan['base'],paint_box=rect,reviewed_by_human=False,
                    impact=_impact(im.crop(rect),out.crop(rect)))

