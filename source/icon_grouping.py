"""Complete monochrome assets, not contour fragments or holes."""
import numpy as np
from PIL import Image

def _runs(values,gap):
    indices=np.flatnonzero(values)
    if not len(indices):return []
    groups=[];start=last=int(indices[0])
    for value in indices[1:]:
        value=int(value)
        if value-last>gap+1:groups.append((start,last+1));start=value
        last=value
    groups.append((start,last+1));return groups

def complete_icons(image,*,single=False):
    from cutout_engine import flat_icon_mask
    mask=flat_icon_mask(image)
    if mask is None:return None
    # Bound analysis; final boxes and alpha are in original pixels.
    sample=mask.copy();sample.thumbnail((1600,1600));pixels=np.asarray(sample)>96
    h,w=pixels.shape
    if single:boxes=[mask.getbbox()]
    else:
        import cv2
        count,_,stats,_=cv2.connectedComponentsWithStats(pixels.astype('uint8'),8)
        components=[s for s in stats[1:] if s[cv2.CC_STAT_AREA]>=max(10,w*h*.0001)]
        if not components:return []
        height=max(int(s[cv2.CC_STAT_HEIGHT]) for s in components)
        gap=max(2,round(height*.18))
        bands=_runs(pixels.any(axis=1),gap)
        bands=[(a,b) for a,b in bands if b-a>=height*.60]
        boxes=[]
        for top,bottom in bands:
            strip=pixels[top:bottom]
            for left,right in _runs(strip.any(axis=0),gap):
                ys,xs=np.nonzero(strip[:,left:right])
                if not len(xs) or (right-left)<max(4,height*.12):continue
                box=[left+int(xs.min()),top+int(ys.min()),left+int(xs.max())+1,top+int(ys.max())+1]
                if box[3]-box[1]<height*.45:continue
                boxes.append([round(box[0]*image.width/w),round(box[1]*image.height/h),round(box[2]*image.width/w),round(box[3]*image.height/h)])
    result=[]
    for box in boxes:
        if box is None:continue
        a,b,c,d=box
        box=[max(0,a-2),max(0,b-2),min(image.width,c+2),min(image.height,d+2)]
        result.append({'name':'完整图标_'+str(len(result)+1).zfill(3),'box':box,'kind':'icon','element_type':'icon','enabled':True,'source':'local','detectors':['whole_icon_projection'],'grouping':'complete_icon'})
    return result or None

def retire_fragments(existing,incoming):
    """Only replace unreviewed automatic pieces inside a newly complete asset."""
    complete=[r['box'] for r in incoming if r.get('grouping')=='complete_icon']
    def fragment(row):
        if row.get('locked') or row.get('reviewed') or row.get('strokes') or row.get('mask_method')=='manual' or row.get('source')!='local':return False
        a,b,c,d=row['box'];area=(c-a)*(d-b)
        return any(a>=x-2 and b>=y-2 and c<=z+2 and d<=t+2 and area<(z-x)*(t-y)*.95 for x,y,z,t in complete)
    return [row for row in existing if not fragment(row)]
