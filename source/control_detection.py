"""Offline multi-scale UI candidate detection; this is not OCR or semantics.

OpenCV's connected components, contour hierarchy and MSER propose complementary
geometry. Text lines and surrounding controls remain separate, as in screen
parsing pipelines. No OmniParser/PaddleOCR model or weights are bundled here.
References checked 2026-10-30:
https://docs.opencv.org/4.x/d3/d28/classcv_1_1MSER.html
https://docs.opencv.org/4.x/df/d0d/tutorial_find_contours.html
https://github.com/microsoft/OmniParser
https://github.com/PaddlePaddle/PaddleOCR
"""
import math
import cv2
import numpy as np
from PIL import Image

MAX_PIXELS = 24_000_000
MAX_SIDE = 1800
MAX_CANDIDATES = 300
MAX_COMPONENTS = 3000
MAX_GLYPHS = 2500
MODES = frozenset(('ui', 'illustration', 'text'))


def _area(box):
    return max(0, box[2]-box[0]) * max(0, box[3]-box[1])


def _intersection(a, b):
    return max(0, min(a[2], b[2])-max(a[0], b[0])) * max(0, min(a[3], b[3])-max(a[1], b[1]))


def _iou(a, b):
    overlap = _intersection(a, b)
    return overlap / max(1, _area(a)+_area(b)-overlap)


def _inside(inner, outer, fraction=.94):
    return _intersection(inner, outer) >= _area(inner)*fraction


def _candidate(box, kind, score, method, *, solid=False):
    return {'box':list(box), 'element_type':kind, 'detection_score':score,
            'detectors':[method], '_solid':solid}


def _components(mask):
    count, _, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), 8)
    if count <= 1:
        return []
    stats = stats[1:]
    # Selection is bounded even for photographic texture/noise. Tiny regions
    # are not made into hundreds of fictitious controls.
    stats = stats[(stats[:,cv2.CC_STAT_AREA] >= 8)]
    if len(stats) > MAX_COMPONENTS:
        stats = stats[np.argsort(stats[:,cv2.CC_STAT_AREA])[-MAX_COMPONENTS:]]
    return [(int(x),int(y),int(x+w),int(y+h),int(area)) for x,y,w,h,area in stats]


def _foreground(rgb, alpha):
    h,w = alpha.shape
    border = np.concatenate((rgb[0],rgb[-1],rgb[:,0],rgb[:,-1]))
    codes = border.astype(np.int32)//16
    codes = codes[:,0]*256+codes[:,1]*16+codes[:,2]
    histogram = np.bincount(codes,minlength=4096)
    code = int(histogram.argmax())
    color = np.array([code//256,code//16%16,code%16],dtype=np.int16)*16+8
    distance = np.max(np.abs(rgb.astype(np.int16)-color),axis=2)
    border_alpha = np.concatenate((alpha[0],alpha[-1],alpha[:,0],alpha[:,-1]))
    transparent = np.count_nonzero(border_alpha < 32) > len(border_alpha)*.35
    if transparent:
        return (alpha > 32), True, True
    flat_background=float(np.mean(np.max(np.abs(border.astype(np.int16)-color),axis=1)<=28))>.65
    return (distance > 28) & (alpha > 32), False, flat_background


def _background_candidates(rgb, alpha, mode):
    mask, transparent, flat_background = _foreground(rgb,alpha)
    h,w = alpha.shape
    candidates=[]
    if mode=='illustration' and not (transparent or flat_background):
        return candidates
    for x0,y0,x1,y1,count in _components(mask):
        bw,bh=x1-x0,y1-y0;area=bw*bh
        if bw<5 or bh<5 or area>w*h*.84:
            continue
        fill=count/area
        if mode=='illustration':
            # Only separated silhouettes on a visible background are supported
            # locally. Connected photographic scenery is not a semantic person.
            if area<w*h*.003 or fill<.22 or (not transparent and area>w*h*.55):
                continue
            kind='object';score=.55
        else:
            kind='ui' if bw>=36 and bh>=22 and area>=900 and (bw/bh>1.4 or fill<.5) else 'icon'
            score=.72 if kind=='ui' else .60
        candidates.append(_candidate([x0,y0,x1,y1],kind,score,'alpha_components' if transparent else 'background_components',solid=fill>.93))
    # A black label fragment inside a button is not a second background object.
    # Text/real nested controls are added by independent detectors below.
    return [c for c in candidates if not any(c is not outer and _area(c['box'])<_area(outer['box'])*.8 and _inside(c['box'],outer['box']) for outer in candidates)]


def _rectangles(rgb):
    h,w=rgb.shape[:2];result=[]
    for scale in (1.0,.60):
        resized=rgb if scale==1 else cv2.resize(rgb,None,fx=scale,fy=scale,interpolation=cv2.INTER_AREA)
        gray=cv2.cvtColor(resized,cv2.COLOR_RGB2GRAY)
        # Separate chromatic edges catch equally bright, differently colored UI.
        lab=cv2.cvtColor(resized,cv2.COLOR_RGB2LAB)
        edges=cv2.Canny(cv2.GaussianBlur(gray,(3,3),0),35,110)
        for channel in (1,2):
            edges=cv2.bitwise_or(edges,cv2.Canny(lab[:,:,channel],25,90))
        edges=cv2.morphologyEx(edges,cv2.MORPH_CLOSE,np.ones((3,3),np.uint8))
        contours,_=cv2.findContours(edges,cv2.RETR_TREE,cv2.CHAIN_APPROX_SIMPLE)
        # Prefer strong closed geometry instead of arbitrary textured fragments.
        contours=sorted(contours,key=cv2.contourArea,reverse=True)[:MAX_COMPONENTS]
        for contour in contours:
            x,y,bw,bh=cv2.boundingRect(contour);area=bw*bh;filled=abs(cv2.contourArea(contour))
            if bw<12 or bh<12 or area<120 or area>resized.shape[0]*resized.shape[1]*.88 or filled/max(1,area)<.65:
                continue
            perimeter=cv2.arcLength(contour,True)
            poly=cv2.approxPolyDP(contour,max(1,.025*perimeter),True)
            if not 4<=len(poly)<=16 or not cv2.isContourConvex(poly):
                continue
            # Rounded boxes may have 8 vertices. Rotated diamonds/triangles are
            # icons, not invented axis-aligned buttons.
            rectangular=filled/area>.87 and len(poly)<=8
            x0,y0=int(math.floor(x/scale)),int(math.floor(y/scale))
            x1,y1=min(w,int(math.ceil((x+bw)/scale))),min(h,int(math.ceil((y+bh)/scale)))
            kind='ui' if rectangular and x1-x0>=36 and y1-y0>=22 and _area([x0,y0,x1,y1])>=900 else 'icon'
            result.append(_candidate([x0,y0,x1,y1],kind,.78 if kind=='ui' else .58,'rectangular_edges_'+str(scale),solid=rectangular))
    return result


def _glyphs(gray):
    h,w=gray.shape
    detector=cv2.MSER_create(4,8,max(30,min(10000,int(w*h*.018))),.23,.2)
    regions,boxes=detector.detectRegions(gray)
    candidates=[]
    for points,(x,y,bw,bh) in zip(regions,boxes):
        fill=len(points)/max(1,bw*bh)
        if not (3<=bw<=max(6,bh*1.8) and 5<=bh<=min(130,max(20,h*.20)) and .10<=fill<=.90):
            continue
        if bw*bh>w*h*.018:
            continue
        sampled=points[::max(1,len(points)//80)]
        color=float(np.median(gray[sampled[:,1],sampled[:,0]]))
        candidates.append({'box':[int(x),int(y),int(x+bw),int(y+bh)],'fill':fill,'color':color})
    # MSER can return many nested variants for the same glyph. Merge geometry
    # before forming words so duplicate variants cannot masquerade as a line.
    kept=[];grid={}
    for row in sorted(candidates,key=lambda c:abs(c['fill']-.45)):
        box=row['box'];key=((box[0]+box[2])//32,(box[1]+box[3])//32)
        nearby=[other for dx in range(-1,2) for dy in range(-1,2) for other in grid.get((key[0]+dx,key[1]+dy),())]
        if any(_iou(box,other['box'])>.55 for other in nearby):
            continue
        kept.append(row)
        grid.setdefault(key,[]).append(row)
        if len(kept)>=MAX_GLYPHS:
            break
    return kept


def _text_lines(rgb, mode):
    gray=cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY)
    if mode=='illustration' and np.count_nonzero(cv2.Canny(gray,60,160))/gray.size>.075:
        # Dense art texture is not evidence of text. The dedicated text mode is
        # available for deliberate inspection; no OCR model is inferred here.
        return []
    glyphs=_glyphs(gray)
    # Similar baseline/height forms a row; horizontal gaps then split separate
    # labels. A whole word/line is proposed, not each letter as a control.
    lines=[]
    for glyph in sorted(glyphs,key=lambda g:((g['box'][1]+g['box'][3])/2,g['box'][0])):
        box=glyph['box'];height=box[3]-box[1];center=(box[1]+box[3])/2
        match=None
        for line in reversed(lines[-80:]):
            if abs(center-line['center'])<=max(height,line['height'])*.38 and max(height,line['height'])/max(1,min(height,line['height']))<=1.9:
                match=line;break
        if match is None:
            lines.append({'center':center,'height':height,'glyphs':[glyph]})
        else:
            match['glyphs'].append(glyph)
            match['center']=float(np.median([(g['box'][1]+g['box'][3])/2 for g in match['glyphs']]))
            match['height']=float(np.median([g['box'][3]-g['box'][1] for g in match['glyphs']]))
    candidates=[]
    for line in lines:
        groups=[]
        for glyph in sorted(line['glyphs'],key=lambda g:g['box'][0]):
            if not groups or glyph['box'][0]-max(g['box'][2] for g in groups[-1])>line['height']*1.35:
                groups.append([glyph])
            else:groups[-1].append(glyph)
        for group in groups:
            if len(group)<(4 if mode=='illustration' else 2):
                continue
            boxes=[g['box'] for g in group];box=[min(b[0] for b in boxes),min(b[1] for b in boxes),max(b[2] for b in boxes),max(b[3] for b in boxes)]
            bw,bh=box[2]-box[0],box[3]-box[1]
            heights=[b[3]-b[1] for b in boxes]
            # Consistent ink color and glyph size suppress photographic texture.
            colors=[g['color'] for g in group]
            if bw<bh*1.1 or bh>np.median(heights)*1.9 or np.std(heights)>np.mean(heights)*.40:
                continue
            if mode=='illustration' and (np.std(colors)>22 or bw<bh*2.5):
                continue
            # Include adjacent thin strokes that MSER may omit (e.g. the first
            # E or last l), while retaining the detected ink polarity/color.
            padding=max(3,int(bh*1.2));left=max(0,box[0]-padding);right=min(gray.shape[1],box[2]+padding)
            top=max(0,box[1]-2);bottom=min(gray.shape[0],box[3]+2)
            roi=gray[top:bottom,left:right];background=float(np.median(roi));ink=float(np.median(colors))
            if abs(ink-background)>35:
                strokes=(np.abs(roi.astype(np.float32)-background)>30)&(np.abs(roi.astype(np.float32)-ink)<45)
                ys,xs=np.nonzero(strokes)
                if len(xs):box=[min(box[0],left+int(xs.min())),min(box[1],top+int(ys.min())),max(box[2],left+int(xs.max())+1),max(box[3],top+int(ys.max())+1)]
            candidates.append(_candidate(box,'text',.66,'mser_text_line'))
    return candidates


def _fuse(candidates, mode, size):
    w,h=size;kept=[]
    # MSER variants can form overlapping fragments of the same printed line.
    # Fuse baseline-compatible fragments before cross-detector suppression.
    text_rows=[]
    for row in sorted((c for c in candidates if c['element_type']=='text'),key=lambda c:(c['box'][1],c['box'][0])):
        box=row['box'];matched=None
        for other in text_rows:
            a=other['box'];ha,hb=a[3]-a[1],box[3]-box[1]
            gap=max(0,a[0]-box[2],box[0]-a[2])
            if abs((a[1]+a[3]-box[1]-box[3])/2)<=max(ha,hb)*.38 and max(ha,hb)<=min(ha,hb)*1.8 and gap<=max(ha,hb)*1.35:
                matched=other;break
        if matched is None:text_rows.append(row)
        else:
            a=matched['box'];matched['box']=[min(a[0],box[0]),min(a[1],box[1]),max(a[2],box[2]),max(a[3],box[3])]
    changed=True
    while changed:
        changed=False
        for index,row in enumerate(text_rows):
            box=row['box']
            for other in text_rows[index+1:]:
                a=other['box'];ha,hb=a[3]-a[1],box[3]-box[1]
                gap=max(0,a[0]-box[2],box[0]-a[2])
                if abs((a[1]+a[3]-box[1]-box[3])/2)<=max(ha,hb)*.38 and max(ha,hb)<=min(ha,hb)*1.8 and gap<=max(ha,hb)*1.35:
                    row['box']=[min(a[0],box[0]),min(a[1],box[1]),max(a[2],box[2]),max(a[3],box[3])];text_rows.remove(other);changed=True;break
            if changed:break
    text_rows=[row for row in text_rows if not any(row is not other and _area(row['box'])<_area(other['box'])*.85 and _inside(row['box'],other['box']) for other in text_rows)]
    candidates=[c for c in candidates if c['element_type']!='text']+text_rows
    for row in sorted(candidates,key=lambda c:c['detection_score'],reverse=True):
        box=row['box'];area=_area(box)
        if area>=w*h*.90 or (box[2]-box[0]>=w*.97 and box[3]-box[1]>=h*.90):
            continue
        duplicate=None
        for other in kept:
            # Text inside a button is meaningful hierarchy, not an overlap error.
            if (row['element_type']=='text') != (other['element_type']=='text'):
                continue
            if _iou(box,other['box'])>.80 and max(abs(a-b) for a,b in zip(box,other['box']))<=6:
                duplicate=other;break
        if duplicate is not None:
            duplicate['detectors']=sorted(set(duplicate['detectors']+row['detectors']))
            # Expand a few pixels to preserve the complete visible border.
            duplicate['box']=[min(box[0],duplicate['box'][0]),min(box[1],duplicate['box'][1]),max(box[2],duplicate['box'][2]),max(box[3],duplicate['box'][3])]
            continue
        kept.append(row)
    controls=[r for r in kept if r['element_type']=='ui']
    texts=[r for r in kept if r['element_type']=='text']
    cleaned=[]
    for row in kept:
        box=row['box']
        if row['element_type']!='text' and any(_inside(box,[t['box'][0]-3,t['box'][1]-3,t['box'][2]+3,t['box'][3]+3],.90) for t in texts):
            continue
        # Very small rectangular fragments inside a larger control are usually
        # glyphs or border details. Nested actual buttons are kept independently.
        if row['element_type']=='icon' and row.get('_solid') and _area(box)<1000 and any(_inside(box,c['box']) and _area(box)<_area(c['box'])*.40 for c in controls):
            continue
        cleaned.append(row)
    limit=40 if mode=='illustration' else MAX_CANDIDATES
    return sorted(cleaned,key=lambda r:(-r['detection_score'],r['box'][1],r['box'][0]))[:limit]


def detect_controls(image, mode='ui'):
    """Return original-pixel candidate regions; workers, not Tk, call this.

    `ui`: controls, nested rectangular frames, icons and text-line candidates.
    `text`: text-line geometry only, without transcribing or inventing wording.
    `illustration`: conservative separated silhouettes/text; dense scene content
    may return no proposals and should use explicit AI recognition/manual boxes.
    Confidence is None because no calibrated semantic model ran. Every returned
    region requires visual confirmation, especially on photos/illustrations.
    """
    if mode not in MODES:
        raise ValueError('识别模式须为 ui、illustration 或 text。')
    if not isinstance(image,Image.Image) or image.width<1 or image.height<1 or image.width*image.height>MAX_PIXELS:
        raise ValueError('本机识别需要不超过2400万像素的有效图片。')
    original=image.size;sample=image.convert('RGBA');sample.thumbnail((MAX_SIDE,MAX_SIDE),Image.Resampling.LANCZOS)
    rgba=np.asarray(sample);alpha=rgba[:,:,3]
    # Transparent hidden RGB must not appear as visible UI controls.
    rgb=np.asarray(Image.alpha_composite(Image.new('RGBA',sample.size,'white'),sample).convert('RGB'))
    candidates=[]
    if mode!='text':
        candidates.extend(_background_candidates(rgb,alpha,mode))
        if mode=='ui':candidates.extend(_rectangles(rgb))
    candidates.extend(_text_lines(rgb,mode))
    candidates=_fuse(candidates,mode,sample.size)
    sx,sy=original[0]/sample.width,original[1]/sample.height
    labels={'ui':'控件','text':'文字区域','icon':'图标','object':'视觉区域_待确认'}
    rows=[]
    for row in sorted(candidates,key=lambda r:(r['box'][1],r['box'][0])):
        x0,y0,x1,y1=row['box'];box=[max(0,math.floor(x0*sx)-2),max(0,math.floor(y0*sy)-2),min(original[0],math.ceil(x1*sx)+2),min(original[1],math.ceil(y1*sy)+2)]
        if box[0]>=box[2] or box[1]>=box[3]:continue
        kind=row['element_type']
        rows.append({'name':labels[kind]+'_%03d'%(len(rows)+1),'box':box,'enabled':True,
                     'element_type':kind,'kind':'text' if kind=='text' else 'object' if kind=='object' else 'control',
                     'confidence':None,'source':'local','review_required':True,
                     'detection_score':row['detection_score'],'score_kind':'geometry_heuristic','detectors':row['detectors']})
    return rows
