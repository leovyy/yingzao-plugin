"""Morph independently generated poses using explicitly reviewed anatomy points.

Each source is sampled into the same intermediate anatomy before textures mix.
Transparent pixels are premultiplied, so hidden model-return RGB cannot bleed.
"""
import numpy as np
import cv2
from PIL import Image

def _kernel(a,b):
    r2=((a[:,None,:]-b[None,:,:])**2).sum(axis=2)
    return r2*np.log(np.maximum(r2,1e-12))

def inverse_map(target,source,size):
    w,h=size;target=np.asarray(target,dtype=np.float64)/[w,h];source=np.asarray(source,dtype=np.float64)/[w,h]
    n=len(target);p=np.column_stack([np.ones(n),target]);matrix=np.block([[_kernel(target,target)+np.eye(n)*1e-9,p],[p.T,np.zeros((3,3))]])
    coefficients=np.linalg.solve(matrix,np.vstack([source,np.zeros((3,2))]))
    sw,sh=max(2,w//4),max(2,h//4);yy,xx=np.mgrid[:sh,:sw];grid=np.column_stack([(xx.ravel()+.5)/sw-.5/w,(yy.ravel()+.5)/sh-.5/h])
    mapped=(_kernel(grid,target)@coefficients[:n]+np.column_stack([np.ones(len(grid)),grid])@coefficients[n:]).reshape(sh,sw,2)
    mapped=cv2.resize(mapped.astype(np.float32),(w,h),interpolation=cv2.INTER_LINEAR);mapped[:,:,:]*=[w,h]
    return mapped[:,:,0],mapped[:,:,1]

def _shape(points,times,t):
    i=max(k for k,v in enumerate(times) if v<=t);j=(i+1)%len(times);end=times[j] if j else 1;dt=end-times[i];u=(t-times[i])/dt
    derivatives=[]
    for k in range(len(times)):
        prev=(k-1)%len(times);nxt=(k+1)%len(times);before=(times[k]-times[prev])%1;after=(times[nxt]-times[k])%1
        left=(points[k]-points[prev])/before;right=(points[nxt]-points[k])/after
        # Monotone coordinate tangents retain anticipation and recoil without
        # overshooting jaws or pausing at every non-extremum keyframe.
        slope=(left*after+right*before)/(before+after)
        slope=np.where(left*right<=0,0,np.sign(slope)*np.minimum(np.abs(slope),3*np.minimum(np.abs(left),np.abs(right))))
        derivatives.append(slope)
    target=(2*u**3-3*u*u+1)*points[i]+(u**3-2*u*u+u)*dt*derivatives[i]+(-2*u**3+3*u*u)*points[j]+(u**3-u*u)*dt*derivatives[j]
    return i,j,u,target

def frame(images,points,times,t,texture_source=None):
    t=float(t)%1;points=np.asarray(points,dtype=np.float64);i,j,u,target=_shape(points,times,t)
    if texture_source is not None:
        if type(texture_source) is not int or not 0<=texture_source<len(images):raise ValueError('Persistent painted pose must be an actual supplied source')
        if np.max(np.abs(target-points[texture_source]))<1e-7:return images[texture_source].copy()
        rgba=np.asarray(images[texture_source],dtype=np.float32)/255;rgba[:,:,:3]*=rgba[:,:,3,None]
        mx,my=inverse_map(target,points[texture_source],images[texture_source].size)
        rgba=cv2.remap(rgba,mx,my,cv2.INTER_LINEAR,borderMode=cv2.BORDER_CONSTANT);rgba[:,:,:3]/=np.maximum(rgba[:,:,3,None],1e-6)
        return Image.fromarray(np.uint8(np.rint(np.clip(rgba,0,1)*255)))
    if u<1e-9:return images[i].copy()
    sampled=[]
    for k in (i,j):
        rgba=np.asarray(images[k],dtype=np.float32)/255;rgba[:,:,:3]*=rgba[:,:,3,None]
        mx,my=inverse_map(target,points[k],images[k].size)
        sampled.append(cv2.remap(rgba,mx,my,cv2.INTER_LINEAR,borderMode=cv2.BORDER_CONSTANT))
    blend=u*u*(3-2*u)
    # Anatomy controls establish the shared pose. Residual optical alignment
    # follows the actually painted eye/teeth/mane detail within that pose;
    # sparse controls alone cannot align every stroke of separate model returns.
    h,w=sampled[0].shape[:2];scale=min(1,640/w);sw,sh=round(w*scale),round(h*scale)
    gray=[cv2.resize(cv2.cvtColor(np.uint8(np.clip(a[:,:,:3],0,1)*255),cv2.COLOR_RGB2GRAY),(sw,sh),interpolation=cv2.INTER_AREA) for a in sampled]
    aligned=[];yy,xx=np.mgrid[:h,:w].astype(np.float32)
    for k,amount in ((0,blend),(1,1-blend)):
        field=cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_MEDIUM).calc(gray[k],gray[1-k],None)
        field=cv2.resize(field,(w,h))/scale;field=cv2.GaussianBlur(field,(0,0),1);field=np.clip(field,-w*.04,w*.04)
        aligned.append(cv2.remap(sampled[k],xx-field[:,:,0]*amount,yy-field[:,:,1]*amount,cv2.INTER_LINEAR,borderMode=cv2.BORDER_CONSTANT))
    rgba=aligned[0]*(1-blend)+aligned[1]*blend
    rgba[:,:,:3]/=np.maximum(rgba[:,:,3,None],1e-6)
    return Image.fromarray(np.uint8(np.rint(np.clip(rgba,0,1)*255)))
