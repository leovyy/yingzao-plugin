"""Independent UV raster/projection math. No model calls or Blender dependency."""
import hashlib,json,math,re
from pathlib import Path

SCHEMA=1
IDENT=re.compile(r'[a-zA-Z0-9_-]{1,64}\Z')

def identity(value):
    if not isinstance(value,str) or not IDENT.fullmatch(value):raise ValueError('Invalid texture operation identity')
    return value

def digest(value):return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()

def file_sha(path):
    with Path(path).open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()

def owned(root,value):
    if not isinstance(value,str) or not value or '\\' in value:raise ValueError('Owned relative path required')
    base=Path(root).resolve();p=base/value
    if Path(value).is_absolute() or not p.resolve().is_relative_to(base):raise ValueError('Texture path leaves project')
    for parent in (p,*p.parents):
        if parent==base:break
        if parent.is_symlink():raise ValueError('Texture paths must not follow links')
    return p.resolve()

def resolution(value):
    if type(value) is not int or not 32<=value<=4096:raise ValueError('Texture resolution must be 32..4096')
    return value

def pixels(uv,size):
    """Pixel centers, bottom-up UV convention. Return integer XY and barycentrics."""
    import numpy as np
    uv=np.asarray(uv,dtype=np.float64)
    if uv.shape!=(3,2) or not np.isfinite(uv).all() or (uv<0).any() or (uv>1).any():raise ValueError('Unique 0..1 UV triangles required')
    lo=np.maximum(0,np.ceil(uv.min(0)*size-.5).astype(int));hi=np.minimum(size-1,np.floor(uv.max(0)*size-.5).astype(int))
    if np.any(hi<lo):return np.empty((0,2),int),np.empty((0,3))
    x,y=np.meshgrid(np.arange(lo[0],hi[0]+1),np.arange(lo[1],hi[1]+1));xy=np.column_stack((x.ravel(),y.ravel()))
    p=(xy+.5)/size;a,b,c=uv;v0=b-a;v1=c-a;den=v0[0]*v1[1]-v1[0]*v0[1]
    if abs(den)<1e-12:return np.empty((0,2),int),np.empty((0,3))
    d=p-a;u=(d[:,0]*v1[1]-v1[0]*d[:,1])/den;v=(v0[0]*d[:,1]-d[:,0]*v0[1])/den
    bary=np.column_stack((1-u-v,u,v));keep=np.all(bary>=-1e-9,axis=1)
    return xy[keep],bary[keep]

def sample(image,uv):
    import numpy as np
    image=np.asarray(image);uv=np.asarray(uv,dtype=np.float64)
    h,w=image.shape[:2];x=np.clip(uv[:,0]*w-.5,0,w-1);y=np.clip(uv[:,1]*h-.5,0,h-1)
    x0=x.astype(int);y0=y.astype(int);x1=np.minimum(x0+1,w-1);y1=np.minimum(y0+1,h-1)
    fx=(x-x0)[:,None];fy=(y-y0)[:,None]
    return image[y0,x0]*(1-fx)*(1-fy)+image[y0,x1]*fx*(1-fy)+image[y1,x0]*(1-fx)*fy+image[y1,x1]*fx*fy

def camera_project(points,projection,view_matrix):
    import numpy as np
    points=np.asarray(points);clip=np.column_stack((points,np.ones(len(points))))@np.asarray(view_matrix).T@np.asarray(projection).T
    good=clip[:,3]>1e-9;ndc=clip[:,:3]/np.maximum(clip[:,3:4],1e-9)
    good&=np.all(np.abs(ndc)<=1+1e-8,axis=1)
    return (ndc[:,:2]+1)*.5,good

def blend(base,layers,allowed):
    """Only explicit writable texels change. Unobserved/unselected texels retain base."""
    import numpy as np
    base=np.asarray(base,dtype=np.float32);allowed=np.asarray(allowed,dtype=bool)
    total=np.zeros(base.shape[:2],np.float64);color=np.zeros(base.shape,np.float64)
    for image,weight in layers:
        image=np.asarray(image);weight=np.asarray(weight,dtype=np.float64)
        if image.shape!=base.shape or weight.shape!=allowed.shape or not np.isfinite(image).all() or not np.isfinite(weight).all():raise ValueError('Projection layer shape/value mismatch')
        weight=np.maximum(0,weight)*allowed
        total+=weight;color+=image*weight[...,None]
    seen=total>1e-12;result=base.copy();result[seen]=color[seen]/total[seen,None]
    if not np.array_equal(result[~allowed],base[~allowed]):raise ValueError('Protected texels changed')
    return result,seen,total

def coverage_report(occupied,seen,allowed):
    import numpy as np
    occupied=np.asarray(occupied,bool);seen=np.asarray(seen,bool);allowed=np.asarray(allowed,bool)
    target=occupied&allowed;total=int(target.sum());covered=int((target&seen).sum())
    return dict(target_texels=total,covered_texels=covered,uncovered_texels=total-covered,coverage=None if not total else covered/total,
                coverage_scope='selected_uv_surface_only',visual_acceptance=False)
