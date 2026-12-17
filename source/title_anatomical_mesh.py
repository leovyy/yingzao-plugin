"""Local piecewise-affine motion: a coherent painted face never uses a global TPS."""
import cv2,numpy as np
from PIL import Image
from title_landmark_motion import _shape

def triangles(points,size):
    w,h=size;points=np.asarray(points,np.float32);sub=cv2.Subdiv2D((0,0,w+1,h+1))
    for p in points:sub.insert(tuple(map(float,p)))
    result=[]
    for triangle in sub.getTriangleList().reshape(-1,3,2):
        ids=[]
        for p in triangle:
            distance=np.linalg.norm(points-p,axis=1);i=int(distance.argmin())
            if distance[i]>.1:break
            ids.append(i)
        if len(ids)==3 and len(set(ids))==3:result.append(ids)
    return result

def frame(images,points,times,t,faces=None):
    t=float(t)%1;points=np.asarray(points,float);i,j,u,target=_shape(points,times,t)
    if u<1e-9:return images[i].copy()
    # Nearest actual painted surface retains one silhouette; both neighbouring
    # poses still determine the smooth, monotone anatomical trajectory.
    k=i if u<.5 else j;source=points[k];im=images[k];w,h=im.size
    faces=faces or triangles(points.mean(axis=0),im.size)
    mx,my=np.meshgrid(np.arange(w,dtype=np.float32),np.arange(h,dtype=np.float32))
    for ids in faces:
        dst=target[ids].astype(np.float32);src=source[ids].astype(np.float32)
        area=lambda p:float((p[1,0]-p[0,0])*(p[2,1]-p[0,1])-(p[1,1]-p[0,1])*(p[2,0]-p[0,0]))
        if abs(area(dst))<1e-4 or area(src)*area(dst)<=0:raise ValueError('Anatomical mesh folded; inspect the actual control points.')
        x0=max(0,int(np.floor(dst[:,0].min())));x1=min(w,int(np.ceil(dst[:,0].max()))+1)
        y0=max(0,int(np.floor(dst[:,1].min())));y1=min(h,int(np.ceil(dst[:,1].max()))+1)
        if x1<=x0 or y1<=y0:continue
        yy,xx=np.mgrid[y0:y1,x0:x1].astype(np.float32);matrix=cv2.getAffineTransform(dst,src)
        mask=np.zeros((y1-y0,x1-x0),np.uint8);cv2.fillConvexPoly(mask,np.rint(dst-[x0,y0]).astype(np.int32),1)
        local=mask.astype(bool);vx=matrix[0,0]*xx+matrix[0,1]*yy+matrix[0,2];vy=matrix[1,0]*xx+matrix[1,1]*yy+matrix[1,2]
        mx[y0:y1,x0:x1][local]=vx[local];my[y0:y1,x0:x1][local]=vy[local]
    rgba=np.array(im,dtype=np.float32)/255;rgba[:,:,:3]*=rgba[:,:,3,None]
    rgba=cv2.remap(rgba,mx,my,cv2.INTER_LINEAR,borderMode=cv2.BORDER_CONSTANT);rgba[:,:,:3]/=np.maximum(rgba[:,:,3,None],1e-6)
    return Image.fromarray(np.uint8(np.rint(np.clip(rgba,0,1)*255)))
