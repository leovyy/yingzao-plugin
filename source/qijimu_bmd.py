"""Local, deterministic rock-golem authoring for QiJiMU's native BMD v10.

This adapter authors a specific articulated rock creature, not arbitrary
image-to-3D. The approved image is provenance, not a texture or a mesh claim.
Coordinates: Z up, front -Y. Vertices are in their owning bone's local space.
"""
import hashlib
import json
import math
from pathlib import Path
import struct

import numpy as np
from PIL import Image, ImageDraw

SCHEMA = 1
ACTIONS = ['idle', 'idle_alert', 'walk', 'attack', 'attack_heavy', 'hit', 'death', 'appear', 'attack_sweep', 'attack_overhead', 'run']
KEYS = 25


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def ozt(image, path):
    """OZT's 16-byte prefix plus dimensions/depth and bottom-up BGRA."""
    rgba = np.array(image.convert('RGBA'))
    h, w = rgba.shape[:2]
    if w > 1024 or h > 1024 or w & (w-1) or h & (h-1):
        raise ValueError('Native OZT requires a power-of-two canvas <=1024.')
    Path(path).write_bytes(bytes(16) + struct.pack('<hhBB', w, h, 32, 8) + rgba[::-1, :, [2, 1, 0, 3]].tobytes())


def _rotation(r):
    x, y, z = r
    cx,sx,cy,sy,cz,sz=math.cos(x),math.sin(x),math.cos(y),math.sin(y),math.cos(z),math.sin(z)
    return np.array([[cz*cy,cz*sy*sx-sz*cx,cz*sy*cx+sz*sx],
                     [sz*cy,sz*sy*sx+cz*cx,sz*sy*cx-cz*sx],[-sy,cy*sx,cy*cx]])


class Golem:
    def __init__(self):
        self.bones=[]
        self.meshes=[[], []]
        self.rng=np.random.default_rng(41112)
        self.bone('root', -1, (0,0,156))
        self.bone('chest', 0, (0,0,54))
        self.bone('head', 1, (0,-4,65))
        for side in (-1,1):
            suffix='L' if side<0 else 'R'
            arm=self.bone('upper_arm_'+suffix,1,(side*63,0,31))
            fore=self.bone('forearm_'+suffix,arm,(side*24,0,-51))
            self.bone('hand_'+suffix,fore,(side*10,-3,-49))
            thigh=self.bone('thigh_'+suffix,0,(side*29,0,-17))
            calf=self.bone('calf_'+suffix,thigh,(side*4,3,-58))
            self.bone('foot_'+suffix,calf,(0,-10,-60))
        self.by_name={b['name']:i for i,b in enumerate(self.bones)}
        # Core underlayers, then overlapping hard-edged stone armor.
        self.rock(0,(0,0,0),(46,28,40))
        self.rock(1,(0,0,6),(70,34,59))
        self.rock(2,(0,-4,11),(28,25,34))
        self.rock(2,(0,-23,4),(22,15,15))
        self.rock(1,(0,-34,25),(18,9,24),material=1)
        for side in (-1,1):
            suffix='L' if side<0 else 'R'
            a,f,h,t,c,foot=[self.by_name[n+'_'+suffix] for n in ('upper_arm','forearm','hand','thigh','calf','foot')]
            for bone,center,size in [(a,(side*7,0,-17),(31,29,43)),(f,(side*5,-2,-21),(33,29,37)),
                                     (h,(side*3,-8,-9),(28,28,28)),(t,(0,0,-23),(28,27,40)),
                                     (c,(0,0,-24),(25,26,40)),(foot,(0,-11,-2),(28,43,16))]:
                self.rock(bone,center,size)
            self.rock(a,(0,-6,13),(46,36,30))
            for j in range(4):
                self.plate(a,(side*(6+j*10),-20+j*3,30-j*7),(24,16,37),rotation=(0,side*.35,side*.2))
            # Long irregular shoulder spines and curved crown horns.
            for j in range(3):
                self.spike(a,(side*(11+j*10),2,25-j*5),(side*(31+j*13),5,65-j*4),11-j*2)
            points=[(side*20,0,29),(side*36,1,35),(side*47,3,52),(side*48,6,73),(side*43,7,87)]
            self.horn(2,points,[12,11,8,5,0])
            self.rock(2,(side*11,-25,17),(8,4,4),material=1)
            for j in range(3):
                self.rock(h,(side*(j-1)*9,-26,-22),(6,14,13))
            # Layered front plates, stronger silhouette and real overlap.
            for j in range(4):
                self.plate(1,(side*(26+j*6),-30+j*2,40-j*18),(27,15,19),rotation=(0,side*.45,side*.3))
            for bone in (a,f,t,c):
                for j in range(3):
                    self.plate(bone,(side*(5+j*3),-24,-j*17),(22-j,13,23),rotation=(0,side*.3,side*.13))
            self.plate(2,(side*14,-28,22),(15,10,18),rotation=(0,side*.25,side*.2))
            self.plate(0,(side*24,-24,-9),(26,12,31),rotation=(0,side*.3,side*.1))
        for z in range(-20,65,17):
            self.spike(1,(0,22,z),(0,51,z+26),13)

    def bone(self,name,parent,pos):
        self.bones.append(dict(name=name,parent=parent,pos=np.array(pos,dtype=float)))
        return len(self.bones)-1

    def rock(self,bone,center,size,material=0,rotation=(0,0,0)):
        center=np.array(center); size=np.array(size); rot=_rotation(rotation)
        lat,lon=5,9
        points=[]
        for j in range(lat+1):
            v=j/lat; phi=math.pi*v
            for i in range(lon+1):
                u=i/lon; theta=2*math.pi*u
                # Seam vertices share their radii; no open UV seam in geometry.
                noise=1+.16*math.sin((i%lon)*5.7+j*8.3+bone)+.05*math.cos(j*3.4+(i%lon)*2.3)
                p=np.array([math.sin(phi)*math.cos(theta), math.sin(phi)*math.sin(theta),math.cos(phi)])*size*noise
                points.append((rot@p+center,(u,v)))
        for j in range(lat):
            for i in range(lon):
                a=j*(lon+1)+i;b=a+1;c=a+lon+1;d=c+1
                for ids in ((a,c,b),(b,c,d)):
                    if j==0 and ids==(a,c,b) or j==lat-1 and ids==(b,c,d):continue
                    self.triangle(bone,[points[k] for k in ids],material)

    def plate(self,bone,center,size,rotation=(0,0,0)):
        """Thick pointed rock slab, not a smooth sphere or a floating flat decal."""
        center=np.array(center);rot=_rotation(rotation);size=np.array(size)
        outline=[(-.8,0,.55),(.15,0,1),(.9,0,.3),(.65,0,-.6),(-.2,0,-1),(-1,0,-.1)]
        front=[rot@(np.array((x,-.8,z))*size)+center for x,y,z in outline]
        back=[rot@(np.array((x*.8,.5,z*.8))*size)+center for x,y,z in outline]
        peak=rot@(np.array((.12,-1.2,.08))*size)+center
        for i in range(6):
            j=(i+1)%6
            self.triangle(bone,[(front[j],(j/6,0)),(front[i],(i/6,0)),(peak,(.5,1))],0)
            self.triangle(bone,[(back[i],(i/6,1)),(front[i],(i/6,0)),(back[j],(j/6,1))],0)
            self.triangle(bone,[(back[j],(j/6,1)),(front[i],(i/6,0)),(front[j],(j/6,0))],0)

    def triangle(self,bone,points,material):
        p=np.array([v[0] for v in points]); normal=np.cross(p[1]-p[0],p[2]-p[0]);length=np.linalg.norm(normal)
        if length<1e-6:return
        self.meshes[material].append((bone,p,normal/length,np.array([v[1] for v in points])))

    def spike(self,bone,start,end,radius):
        self.horn(bone,[start,end],[radius,0])

    def horn(self,bone,points,radii):
        pts=[np.array(p,dtype=float) for p in points];n=9
        rings=[]
        for k,(p,r) in enumerate(zip(pts,radii)):
            axis=pts[min(k+1,len(pts)-1)]-pts[max(k-1,0)];axis/=np.linalg.norm(axis)
            x=np.cross(axis,[0,1,0]);x/=np.linalg.norm(x);y=np.cross(axis,x)
            rings.append([(p+r*(x*math.cos(i*2*math.pi/n)+y*math.sin(i*2*math.pi/n)),(i/n,k/(len(pts)-1))) for i in range(n+1)])
        for k in range(len(pts)-1):
            for i in range(n):
                for tri in ((rings[k][i],rings[k+1][i],rings[k][i+1]),(rings[k][i+1],rings[k+1][i],rings[k+1][i+1])):
                    self.triangle(bone,tri,0)

    def pose(self,action,key):
        t=key/(KEYS-1);s=math.sin(t*math.tau);rots=np.zeros((len(self.bones),3));pos=[b['pos'].copy() for b in self.bones]
        pos[0][2]+=1.4*s
        rots[1][1]=.025*s
        if action in (2,10):
            swing=.45 if action==2 else .7
            for side in ('L','R'):
                phase=1 if side=='L' else -1
                rots[self.by_name['thigh_'+side]][0]=s*swing*phase
                rots[self.by_name['calf_'+side]][0]=max(0,-s*phase)*.6
                rots[self.by_name['upper_arm_'+side]][0]=-s*.33*phase
            pos[0][2]+=2*math.cos(t*math.tau*2)
        elif action in (3,4,8,9):
            # Wind-up, strong downswing, then recovery; not a looping walk.
            swing=np.interp(t,[0,.32,.48,.62,1],[0,-1.9,.85,.45,0])
            for side in ('L','R'):
                strength=1 if action in (4,9) or side=='R' else .24
                rots[self.by_name['upper_arm_'+side]][0]=swing*strength
                rots[self.by_name['forearm_'+side]][0]=min(0,swing)*.25*strength
            rots[1][0]=np.interp(t,[0,.32,.48,1],[0,-.22,.33,0])
            if action==8:rots[1][2]=math.sin(math.pi*t)*1.1
        elif action==5:
            rots[1][0]=-.35*math.sin(math.pi*t);rots[2][0]=-.2*math.sin(math.pi*t)
        elif action==6:
            fall=min(1,max(0,(t-.18)/.67));rots[0][0]=-1.48*fall;pos[0][2]-=117*fall
            rots[1][0]=.22*fall
        elif action==7:
            pos[0][2]-=90*(1-t);rots[1][0]=.2*(1-t)
        return pos,rots

    def write(self,path):
        out=bytearray(b'BMD\x0a'+b'Yingzao Molten Ridge'.ljust(32,b'\0')+struct.pack('<hhh',2,len(self.bones),len(ACTIONS)))
        for material,tris in enumerate(self.meshes):
            count=len(tris)*3
            if count>32767:raise ValueError('BMD per-mesh vertex limit')
            out+=struct.pack('<hhhhh',count,count,count,len(tris),material)
            for bone,p,n,uv in tris:
                for v in p:out+=struct.pack('<h2x3f',bone,*v)
            for ti,(bone,p,n,uv) in enumerate(tris):
                for vi in range(3):out+=struct.pack('<h2x3fh2x',bone,*n,ti*3+vi)
            for bone,p,n,uv in tris:
                for v in uv:out+=struct.pack('<2f',*v)
            for ti in range(len(tris)):
                idx=(ti*3,ti*3+1,ti*3+2,0)
                # Pack=4 aligns LightMapCoord at 28 and the struct to 64.
                out+=struct.pack('<Bx4h4h4h2x8fh2x',3,*idx,*idx,*idx,*([0.]*8),0)
            out+=(b'yz_golem_rock.tga' if material==0 else b'yz_golem_core.tga').ljust(32,b'\0')
        for _ in ACTIONS:out+=struct.pack('<h?',KEYS,False)
        for i,b in enumerate(self.bones):
            out+=b'\0'+b['name'].encode().ljust(32,b'\0')+struct.pack('<h',b['parent'])
            for action in range(len(ACTIONS)):
                poses=[self.pose(action,k) for k in range(KEYS)]
                for pos,rot in poses:out+=struct.pack('<3f',*pos[i])
                for pos,rot in poses:out+=struct.pack('<3f',*rot[i])
        Path(path).write_bytes(out)

    def preview(self,action,key):
        pos,rot=self.pose(action,key);world=[]
        for i,b in enumerate(self.bones):
            m=np.eye(4);m[:3,:3]=_rotation(rot[i]);m[:3,3]=pos[i]
            world.append(m if b['parent']<0 else world[b['parent']]@m)
        view=_rotation((math.radians(-68),0,math.radians(-18)))
        triangles=[]
        light=np.array([-.4,-.7,1]);light/=np.linalg.norm(light)
        for material,tris in enumerate(self.meshes):
            for bone,p,n,uv in tris:
                w=world[bone];verts=(w[:3,:3]@p.T).T+w[:3,3];q=(view@verts.T).T
                shade=.35+.65*max(0,float((w[:3,:3]@n)@light))
                color=np.array((94,87,79) if material==0 else (255,153,36))*shade
                xy=[(256+v[0]*1.12,460-v[1]*1.12) for v in q]
                triangles.append((q[:,2].mean(),xy,tuple(int(x) for x in color)))
        im=Image.new('RGB',(512,512),(18,23,32));d=ImageDraw.Draw(im)
        for _,xy,color in sorted(triangles,key=lambda x:x[0]):d.polygon(xy,fill=color)
        return im


def build(folder,source_sha256):
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
    receipt=folder/'model.json'
    if receipt.exists():
        value=json.loads(receipt.read_text(encoding='utf-8'))
        if value['source_sha256']!=source_sha256 or value.get('generator_sha256')!=sha(__file__):
            raise ValueError('Output folder belongs to another input/generator version.')
        for name,digest in value['files'].items():
            if sha(folder/name)!=digest:raise ValueError('Saved model changed: '+name)
        return value
    golem=Golem();golem.write(folder/'MoltenRidge.bmd')
    # Original periodic surface texture. UVs are explicit on every face.
    y,x=np.mgrid[0:512,0:512];u=x/512;v=y/512
    rng=np.random.default_rng(41);sites=rng.random((54,2));nearest=np.full((512,512),10.);second=nearest.copy();cells=np.zeros((512,512),int)
    for i,(sx,sy) in enumerate(sites):
        dx=np.minimum(abs(u-sx),1-abs(u-sx));dy=np.minimum(abs(v-sy),1-abs(v-sy));d=dx*dx+dy*dy
        closer=d<nearest;second=np.where(closer,nearest,np.minimum(second,d));cells=np.where(closer,i,cells);nearest=np.minimum(nearest,d)
    edge=np.sqrt(second)-np.sqrt(nearest);crack=np.exp(-edge*1100)
    base=50+rng.uniform(-14,14,len(sites))[cells]+rng.normal(0,3,(512,512))
    base+=5*np.sin(u*math.tau*11+2*np.sin(v*math.tau*5))+3*np.cos(v*math.tau*23+np.sin(u*math.tau*7))
    rgb=np.stack([base*(1-crack*.6)+crack*180,base*.91*(1-crack*.8)+crack*37,base*.84*(1-crack*.9)+crack*4],axis=-1).clip(0,255).astype('uint8')
    rock=Image.fromarray(rgb).convert('RGBA');rock.save(folder/'rock.png',optimize=True);ozt(rock,folder/'yz_golem_rock.ozt')
    r=np.sqrt((u-.5)**2+(v-.5)**2);core=np.stack([np.full_like(r,255),125-r*110,20-r*23],axis=-1).clip(0,255).astype('uint8')
    ozt(Image.fromarray(core),folder/'yz_golem_core.ozt')
    frames=[golem.preview(2,k) for k in range(0,24,2)]
    frames[0].save(folder/'walk.webp',save_all=True,append_images=frames[1:],duration=85,loop=0,lossless=True)
    golem.preview(0,0).save(folder/'preview.png',optimize=True)
    for action in (0,3,6):
        f=[golem.preview(action,k) for k in range(0,KEYS,2)]
        f[0].save(folder/(ACTIONS[action]+'.webp'),save_all=True,append_images=f[1:],duration=85,loop=0,lossless=True)
    value=dict(schema=SCHEMA,adapter='qijimu_rock_golem',source_sha256=source_sha256,generator_sha256=sha(__file__),
        image_to_mesh=False,authorship='deterministic articulated rock-golem geometry',
        format='BMD v10',bones=len(golem.bones),triangles=sum(map(len,golem.meshes)),
        actions=ACTIONS,keys_per_action=KEYS,normal_mode='flat_per_face',uv='explicit_spherical_per_part',
        normal_map=False,engine_verified=False,
        preview_kind='software_geometry_preview_not_game_screenshot',
        files={p.name:sha(p) for p in folder.iterdir() if p.is_file()})
    receipt.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')
    return value
