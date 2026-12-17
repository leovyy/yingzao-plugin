"""Bounded, lossless title atlases with explicit page ownership per frame."""
import json,math
from pathlib import Path
from PIL import Image

MAX_EXTENT=8192

def layout(count,size,extent=None,columns=None):
    extent=MAX_EXTENT if extent is None else extent;w,h=size
    if not count or min(w,h)<1 or max(w,h)>extent:raise ValueError('A native frame exceeds the supported atlas page extent.')
    cols=min(columns or math.ceil(math.sqrt(count)),extent//w);capacity=cols*(extent//h)
    return [dict(start=start,count=min(capacity,count-start),columns=cols,rows=math.ceil(min(capacity,count-start)/cols)) for start in range(0,count,capacity)]

def build(frames,entries,folder,save,*,fps,loop=True,columns=None):
    folder=Path(folder);w,h=frames[0].size;pages=layout(len(frames),(w,h),columns=columns)
    regions={};artifacts=[];proof={};page_meta=[]
    for i,page in enumerate(pages):
        name='atlas.png' if i==0 else f'atlas-{i:03}.png'
        atlas=Image.new('RGBA',(page['columns']*w,page['rows']*h));local={}
        for j in range(page['count']):
            index=page['start']+j;x=j%page['columns']*w;y=j//page['columns']*h
            atlas.paste(frames[index],(x,y));row=entries[index]
            region=dict(frame=dict(x=x,y=y,w=w,h=h),rotated=False,trimmed=False,spriteSourceSize=dict(x=0,y=0,w=w,h=h),sourceSize=dict(w=w,h=h),duration=row['duration_ms'])
            local[row['file']]=region;regions[row['file']]=dict(region,image=name) if len(pages)>1 else region
        proof[name]=save(name,atlas);artifacts.append(name)
        meta=dict(image=name,format='RGBA8888',size=dict(w=atlas.width,h=atlas.height),scale='1',fps=fps,loop=loop)
        page_meta.append(dict(image=name,size=meta['size']))
        if len(pages)>1:
            data=f'atlas-page-{i:03}.json';page_meta[-1]['data']=data;artifacts.append(data)
            related=[f'atlas-page-{k:03}.json' for k in range(len(pages)) if k!=i]
            (folder/data).write_text(json.dumps(dict(frames=local,meta=dict(meta,related_multi_packs=related)),ensure_ascii=False,indent=2),'utf-8')
        del atlas
    meta=dict(image=page_meta[0]['image'],format='RGBA8888',size=page_meta[0]['size'],scale='1',fps=fps,loop=loop)
    if len(pages)>1:meta.update(pages=page_meta,atlas_index='per-frame image selects the page; atlas-page-*.json are individual multipack descriptors')
    (folder/'atlas.json').write_text(json.dumps(dict(frames=regions,animations=dict(title=[e['file'] for e in entries]),meta=meta),ensure_ascii=False,indent=2),'utf-8')
    return dict(compression=proof,files=['atlas.json',*artifacts],pages=page_meta)

def artifacts(folder):
    spec=json.loads((Path(folder)/'atlas.json').read_text('utf-8'));pages=spec['meta'].get('pages')
    return ['atlas.json',*(n for p in pages for n in (p['image'],p['data']))] if pages else ['atlas.json',spec['meta']['image']]
