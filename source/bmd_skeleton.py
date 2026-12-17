"""Read existing local BMD hierarchy and ALL animation samples without writes."""
import hashlib,math
from pathlib import Path
import numpy as np
from bmd_reference import Reader,payload


def read(path):
    path=Path(path);raw=path.read_bytes();version,data=payload(raw);r=Reader(data)
    name=r.name();mesh_count=r.count(512);bone_count=r.count(1024);action_count=r.count(1024)
    for _ in range(mesh_count):
        nv,nn,nt,nf=(r.count(32767) for i in range(4));r.take(2+nv*16+nn*20+nt*8+nf*64+32)
    actions=[]
    for i in range(action_count):
        frames=r.count(10000);locked=r.unpack('?')[0]
        lock_positions=np.frombuffer(r.take(frames*12),dtype='<f4').reshape(frames,3).tolist() if locked else []
        actions.append(dict(index=i,frames=frames,locked=locked,lock_positions=lock_positions))
    bones=[]
    for i in range(bone_count):
        dummy=r.unpack('?')[0]
        if dummy:bones.append(dict(index=i,name='Dummy_'+str(i),parent=-1,dummy=True,actions=[]));continue
        bone=dict(index=i,name=r.name(),parent=r.unpack('h')[0],dummy=False,actions=[])
        for a in actions:
            frames=a['frames'];p=np.frombuffer(r.take(frames*12),dtype='<f4').reshape(frames,3).tolist()
            rotation=np.frombuffer(r.take(frames*12),dtype='<f4').reshape(frames,3).tolist()
            bone['actions'].append(dict(positions=p,rotations=rotation))
        bones.append(bone)
    return dict(path=str(path),sha256=hashlib.sha256(raw).hexdigest(),version=version,name=name,bones=bones,actions=actions,
        reader='actual native BMD hierarchy and local position/Euler samples; not a guessed naming map')


def rotation(value):
    x,y,z=value
    cx,sx,cy,sy,cz,sz=math.cos(x),math.sin(x),math.cos(y),math.sin(y),math.cos(z),math.sin(z)
    return np.array([[cz*cy,cz*sy*sx-sz*cx,cz*sy*cx+sz*sx],
        [sz*cy,sz*sy*sx+cz*cx,sz*sy*cx-cz*sx],[-sy,cy*sx,cy*cx]])


def world(skeleton,action=0,frame=0):
    matrices=[]
    for bone in skeleton['bones']:
        matrix=np.eye(4)
        if not bone['dummy']:
            sample=bone['actions'][action];matrix[:3,:3]=rotation(sample['rotations'][frame]);matrix[:3,3]=sample['positions'][frame]
        parent=bone['parent']
        if parent>=0:
            if parent>=len(matrices):raise ValueError('Parent is not ordered before child; requires topological resolver')
            matrix=matrices[parent]@matrix
        matrices.append(matrix)
    return matrices
