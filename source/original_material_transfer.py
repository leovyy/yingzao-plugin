"""Transfer repaired metal colour while retaining original art and VFX pixels.

The generated candidate is a material donor, never the replacement composition.
Registration changes sampled donor colour only; delivered alpha/silhouette and
every pixel outside the explicit material matte remain the registered original.
"""
import hashlib,json,copy
from pathlib import Path
from PIL import Image,ImageOps
import numpy as np
import cv2


def validate(store,pid,project,item,source,value):
    if not isinstance(value,dict) or set(value)-{'base_reference_sha256','material_boxes','protect_boxes','restore_only'} or not {'base_reference_sha256','material_boxes','protect_boxes'}<=set(value) or type(value.get('restore_only',False)) is not bool:raise ValueError('原图材质回填需要原参考SHA、材质选区和光效保护选区。')
    sha=value['base_reference_sha256']
    if sha not in item['reference_sha256']:raise ValueError('回填底稿须为本款已登记原参考。')
    ref=next((r for r in project['attachments'] if r['sha256']==sha),None)
    if not ref:raise ValueError('原参考缺失。')
    path=(store.directory(pid)/ref['file']).resolve()
    if not path.is_relative_to(store.directory(pid).resolve()) or path.is_symlink():raise ValueError('原参考路径无效。')
    from creative_quality import verify_files
    verify_files([dict(file=str(path),sha256=sha)]);verify_files(source['files'])
    with Image.open(path) as im:
        if im.width>item['canvas'][0] or im.height>item['canvas'][1] or 'A' not in im.getbands():raise ValueError('原图必须能1:1放入既定画布并有真实alpha；不静默缩放。')
    w,h=item['canvas']
    for key in ('material_boxes','protect_boxes'):
        boxes=value[key]
        if key=='material_boxes' and value.get('restore_only') and boxes==[]:continue
        if not isinstance(boxes,list) or not 1<=len(boxes)<=32 or any(not isinstance(b,list) or len(b)!=4 or any(type(v) is not int for v in b) or not 0<=b[0]<b[2]<=w or not 0<=b[1]<b[3]<=h for b in boxes):raise ValueError('材质/保护选区须为原生画布内明确像素框。')
    if value.get('restore_only') and value['material_boxes']:raise ValueError('明确回退原图时不同时声明材质修改；不能冒称重新精修。')
    return path


def render(original,donor,canvas_size,material_boxes,protect_boxes,restore_only=False):
    original=original.convert('RGBA');donor=donor.convert('RGBA')
    offset=((canvas_size[0]-original.width)//2,(canvas_size[1]-original.height)//2)
    base=Image.new('RGBA',tuple(canvas_size));base.paste(original,offset)
    a=np.array(base);h,w=a.shape[:2]
    if restore_only:
        return base,Image.new('L',base.size),Image.new('L',base.size,255),dict(original_size=list(original.size),canvas=list(canvas_size),original_offset=list(offset),source_scale=1,restore_only=True,original_reference_restored=True,selected_pixels=0,changed_pixels=0,outside_rgba_unchanged=True,protected_rgba_unchanged=True,alpha_unchanged=True,protected_pixels=w*h,material_refinement_claimed=False)
    # Align donor's visible art to original art as an initial sampling transform.
    # This warps only the material lookup; it never changes original geometry.
    def bounds(im):
        b=im.getchannel('A').point(lambda v:255 if v>=128 else 0).getbbox()
        if not b:raise ValueError('原图/材质供体没有可见主体。')
        return b
    ab=bounds(base);bb=bounds(donor);initial=Image.new('RGBA',tuple(canvas_size));initial.alpha_composite(donor.crop(bb).resize((ab[2]-ab[0],ab[3]-ab[1]),Image.Resampling.LANCZOS),(ab[0],ab[1]));b=np.array(initial)
    def field(ar):
        rgb=ar[:,:,:3].astype(np.float32)*ar[:,:,3,None]/255
        return cv2.GaussianBlur(cv2.cvtColor(np.uint8(rgb),cv2.COLOR_RGB2GRAY),(0,0),3)
    scale=.5
    flow=cv2.calcOpticalFlowFarneback(cv2.resize(field(a),None,fx=scale,fy=scale),cv2.resize(field(b),None,fx=scale,fy=scale),None,.5,6,55,8,7,1.5,0)
    flow=cv2.resize(flow,(w,h))/scale;yy,xx=np.mgrid[:h,:w].astype(np.float32)
    mapped=cv2.remap(b,xx+flow[:,:,0],yy+flow[:,:,1],cv2.INTER_LINEAR,borderMode=cv2.BORDER_CONSTANT)
    r,g,blue=a[:,:,:3].astype(np.float32).transpose(2,0,1)
    mr,mg,mb=mapped[:,:,:3].astype(np.float32).transpose(2,0,1)
    gold=(r>100)&(g>60)&(r>g*1.02)&(r<g*2.10)&(g>blue*1.18)&(a[:,:,3]>230)
    donor_gold=(mr>90)&(mg>50)&(mr>mg*.98)&(mg>mb*1.10)&(mapped[:,:,3]>128)
    area=np.zeros((h,w),bool);protected=np.zeros((h,w),bool)
    for x0,y0,x1,y1 in material_boxes:area[y0:y1,x0:x1]=True
    for x0,y0,x1,y1 in protect_boxes:protected[y0:y1,x0:x1]=True
    # Blue/white energy and red flame colours are outside the metal palette.
    protected|=(np.minimum.reduce((r,g,blue))>210)|((r>g*2.2)&(r>blue*2.0))|((blue>r*.90)&(blue>g*.95))
    matte=gold&donor_gold&area&~protected
    matte=cv2.morphologyEx(np.uint8(matte)*255,cv2.MORPH_CLOSE,np.ones((7,7),np.uint8))
    matte=cv2.erode(matte,np.ones((3,3),np.uint8))
    weight=cv2.GaussianBlur(matte.astype(np.float32)/255,(0,0),1.2)
    weight*=donor_gold&area&~protected&(a[:,:,3]>230)
    selected=weight>0
    if int(selected.sum())<16:raise ValueError('没有足够可验证的材质修复区域。')
    # The original's broad lighting/planes remain dominant. Edge-aware cleanup
    # removes high-frequency crackle; the actual generated donor supplies a
    # restrained clean-metal finish, avoiding donor geometry bleeding through.
    cleaned=cv2.edgePreservingFilter(a[:,:,:3],flags=1,sigma_s=55,sigma_r=.42)
    surface=cleaned.astype(np.float32)*.72+mapped[:,:,:3].astype(np.float32)*.28
    out=a.copy();out[:,:,:3]=np.uint8(np.rint(a[:,:,:3]*(1-weight[:,:,None])+surface*weight[:,:,None]))
    if not np.array_equal(out[~selected],a[~selected]) or not np.array_equal(out[protected],a[protected]) or not np.array_equal(out[:,:,3],a[:,:,3]):raise ValueError('原图保护像素或alpha变化，停止回填。')
    return Image.fromarray(out,'RGBA'),Image.fromarray(np.uint8(selected)*255),Image.fromarray(np.uint8(protected)*255),dict(original_size=list(original.size),canvas=list(canvas_size),original_offset=list(offset),source_scale=1,donor_registration='alpha-bounds affine then dense optical colour lookup; delivered glyph geometry unchanged',surface_cleanup=dict(engine='OpenCV edgePreservingFilter',sigma_s=55,sigma_r=.42,original_surface_weight=.72,actual_generated_donor_weight=.28),selected_pixels=int(selected.sum()),changed_pixels=int(np.any(out!=a,axis=2).sum()),outside_rgba_unchanged=True,protected_rgba_unchanged=True,alpha_unchanged=True,protected_pixels=int(protected.sum()))


def repair(app,run,node,item,project,parent):
    from workflow_composition import _create_external
    from external_steps import operate
    from code_assets import code_asset
    value=node['parameters']['donor_restore'];path=validate(app.store,project['id'],project,item,parent,value)
    with Image.open(path) as im,Image.open(parent['files'][0]['file']) as donor:
        output,mask,protection,proof=render(im,donor,item['canvas'],value['material_boxes'],value['protect_boxes'],value.get('restore_only',False))
    row=_create_external(app,run,node,item,project);claim=operate(app.store,project['id'],'claim',row['id'],owner='native-original-material-transfer',scene_id=row['id'],session_id=run['id'])
    folder=app.root/'workflow-results'/run['id']/node['id'];folder.mkdir(parents=True,exist_ok=False)
    output.save(folder/'master.png');small=Image.new('RGBA',tuple(item['display_size']));view=ImageOps.contain(output,small.size,Image.Resampling.LANCZOS);small.alpha_composite(view,((small.width-view.width)//2,(small.height-view.height)//2));small.save(folder/'display.png')
    mask.save(folder/'material-mask.png');protection.save(folder/'protected-vfx-mask.png')
    files=[dict(path=str(f.resolve()),sha256=hashlib.sha256(f.read_bytes()).hexdigest(),format='png') for f in (folder/'master.png',folder/'display.png',folder/'material-mask.png',folder/'protected-vfx-mask.png')]
    receipt=dict(application='registered original reference restore' if value.get('restore_only') else 'original_material_transfer + actual host image donor',version='original-vfx-lock-1',implementation_sha256=hashlib.sha256(code_asset('original_material_transfer.py').read_bytes()).hexdigest(),operation_id=row['id'],base_reference_sha256=value['base_reference_sha256'],donor_candidate_id=parent['candidate_id'],donor_sha256=parent['files'][0]['sha256'],donor_role='withdrawn_candidate_not_used' if value.get('restore_only') else 'actual_generated_material_donor',material_boxes=value['material_boxes'],protect_boxes=value['protect_boxes'],model_calls=0,**proof)
    return operate(app.store,project['id'],'submit',row['id'],claim_token=claim['claim_token'],files=files,tool_receipt=receipt)
