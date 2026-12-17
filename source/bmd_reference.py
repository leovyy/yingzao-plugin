"""Read MU model references without running game code or changing source files.

The binary layout is verified against the owner's Client.Data BMD reader.
LEA-256 implements the arithmetic specification, not third-party source code:
https://pmc.ncbi.nlm.nih.gov/articles/PMC3926597/ (sections 2.2.4 and 2.3).
Only a first-frame reference pose is exported; this is not an animation importer.
"""
import hashlib,io,json,math,struct
from pathlib import Path
import numpy as np


def lea_decode(data,key):
    if not data or len(data)%16 or len(key)!=32:raise ValueError('BMD LEA数据块无效。')
    delta=(0xc3efe9db,0x44626b02,0x79e27c8a,0x78df30ec,0x715ea49e,0xc785da0a,0xe04ef22a,0xe5c40957)
    def rol(n,b):
        b%=32;n&=0xffffffff
        return ((n<<b)|(n>>(32-b)))&0xffffffff
    words=list(struct.unpack('<8I',key));keys=[]
    for i in range(32):
        row=[]
        for j,bits in enumerate((1,3,6,11,13,17)):
            slot=(6*i+j)%8;words[slot]=rol(words[slot]+rol(delta[i%8],i+j),bits);row.append(words[slot])
        keys.append(row)
    values=np.frombuffer(data,dtype='<u4').reshape(-1,4).copy()
    def rotate(a,b):return (a<<b)|(a>>(32-b))
    for k in reversed(keys):
        a=values[:,3].copy()
        b=(rotate(values[:,0],23)-(a^k[0]))^k[1]
        c=(rotate(values[:,1],5)-(b^k[2]))^k[3]
        d=(rotate(values[:,2],3)-(c^k[4]))^k[5]
        values=np.column_stack((a,b,c,d))
    return values.astype('<u4').tobytes()


class Reader:
    def __init__(self,data):self.data=data;self.offset=0
    def take(self,n):
        if n<0 or self.offset+n>len(self.data):raise ValueError('BMD结构不完整。')
        value=self.data[self.offset:self.offset+n];self.offset+=n;return value
    def unpack(self,fmt):return struct.unpack('<'+fmt,self.take(struct.calcsize('<'+fmt)))
    def count(self,maximum):
        n=self.unpack('h')[0]
        if not 0<=n<=maximum:raise ValueError('BMD结构数量超出限制。')
        return n
    def name(self):return self.take(32).split(b'\0')[0].decode('utf-8','replace')


def payload(data):
    if len(data)>128*1024*1024:raise ValueError('BMD文件超过128MB预览限制。')
    if len(data)<8 or data[:3]!=b'BMD':raise ValueError('这不是BMD模型。')
    version=data[3]
    if version==10:payload=data[4:]
    elif version in (12,15):
        size=struct.unpack_from('<i',data,4)[0]
        if size<=0 or size!=len(data)-8:raise ValueError('BMD加密数据长度不符。')
        encrypted=data[8:]
        if version==15:
            payload=lea_decode(encrypted,bytes.fromhex('cc504513c2a6574ed69a4589bf2fbcd939b3b3bd50bdccb68546d1d61654e087'))
        else:
            key=bytes.fromhex('d17352f6d29acb273eaf593137b3e7a2');previous=0x5e;output=bytearray()
            for i,value in enumerate(encrypted):output.append(((value^key[i%16])-previous)&255);previous=(value+0x3d)&255
            payload=bytes(output)
    else:raise ValueError(f'BMD v{version}尚无适配器；不能声称已看懂外观。')
    return version,payload


def decode(data):
    version,raw=payload(data)
    payload_data=raw
    reader=Reader(raw);name=reader.name();mesh_count=reader.count(512);bone_count=reader.count(1024);action_count=reader.count(1024)
    meshes=[];total=0
    for index in range(mesh_count):
        nv,nn,nt,nf=(reader.count(32767) for _ in range(4));texture=reader.unpack('h')[0]
        total+=nv
        if total>2_000_000:raise ValueError('BMD网格超过预览限制。')
        vertices=[reader.unpack('h2x3f') for _ in range(nv)];reader.take(nn*20)
        uv=[reader.unpack('2f') for _ in range(nt)];faces=[]
        for _ in range(nf):
            triangle=reader.take(64);polygon=triangle[0]
            if polygon not in (3,4):raise ValueError('BMD面片类型无效。')
            vi=struct.unpack_from('<4h',triangle,2)[:polygon];ti=struct.unpack_from('<4h',triangle,18)[:polygon]
            if any(v<0 or v>=nv for v in vi) or any(t<0 or t>=nt for t in ti):raise ValueError('BMD面片索引越界。')
            faces.append((vi,ti))
        meshes.append(dict(vertices=vertices,uv=uv,faces=faces,texture=reader.name()))
    actions=[]
    for _ in range(action_count):
        frames=reader.count(10000);locked=reader.unpack('?')[0]
        if locked:reader.take(frames*12)
        actions.append(frames)
    bones=[]
    for _ in range(bone_count):
        if reader.unpack('?')[0]:bones.append(dict(name='Dummy',parent=-1,matrix=np.eye(4)));continue
        bone_name=reader.name();parent=reader.unpack('h')[0];matrix=np.eye(4)
        if parent< -1 or parent>=bone_count:raise ValueError('BMD骨骼父索引越界。')
        for action,frames in enumerate(actions):
            positions=reader.take(frames*12);rotations=reader.take(frames*12)
            if action==0 and frames:
                position=struct.unpack_from('<3f',positions);x,y,z=struct.unpack_from('<3f',rotations)
                cx,sx,cy,sy,cz,sz=math.cos(x),math.sin(x),math.cos(y),math.sin(y),math.cos(z),math.sin(z)
                matrix[:3,:3]=[[cz*cy,cz*sy*sx-sz*cx,cz*sy*cx+sz*sx],[sz*cy,sz*sy*sx+cz*cx,sz*sy*cx-cz*sx],[-sy,cy*sx,cy*cx]]
                matrix[:3,3]=position
        bones.append(dict(name=bone_name,parent=parent,matrix=matrix))
    remaining=len(payload_data)-reader.offset
    if remaining and not (version==15 and 1<=remaining<=16):raise ValueError('BMD尾部与模型结构不一致。')
    world={}
    def transform(i,seen):
        if i in world:return world[i]
        if i in seen or len(seen)>128:raise ValueError('BMD骨骼关系循环或过深。')
        b=bones[i];m=b['matrix'];p=b['parent']
        if p>=0:m=transform(p,seen|{i})@m
        world[i]=m;return m
    for mesh in meshes:
        points=[]
        for node,x,y,z in mesh['vertices']:
            if node< -1 or node>=bone_count:raise ValueError('BMD顶点骨骼索引越界。')
            point=np.array([x,y,z,1.]);point=transform(node,set())@point if node>=0 else point
            if not np.all(np.isfinite(point)) or max(abs(point))>1e8:raise ValueError('BMD顶点坐标无效。')
            points.append(point[:3].tolist())
        mesh['vertices']=points
    return dict(name=name,version=version,meshes=meshes,bones=len(bones),actions=len(actions),action_frames=actions,vertices=total,
                bone_names=[b['name'] for b in bones[:80]])


def texture_image(path):
    from PIL import Image
    data=path.read_bytes();suffix=path.suffix.lower()
    if suffix=='.ozj':
        image=Image.open(io.BytesIO(data[24:])).convert('RGBA')
        if not data[17]:image=image.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
        return image
    if suffix=='.ozt':
        if len(data)<22:raise ValueError('OZT头无效。')
        w,h,depth=struct.unpack_from('<hhB',data,16)
        if not (0<w<=4096 and 0<h<=4096 and depth in (24,32)):raise ValueError('OZT尺寸或位深无效。')
        image=Image.frombytes('RGBA' if depth==32 else 'RGB',(w,h),data[22:], 'raw','BGRA' if depth==32 else 'BGR').convert('RGBA')
        return image.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
    with Image.open(path) as image:return image.convert('RGBA')


def render_views(model,textures,folder,size=640):
    """Bounded orthographic z-buffer render from decoded geometry and UVs."""
    from PIL import Image
    points=np.array([v for mesh in model['meshes'] for v in mesh['vertices']])
    if not len(points):raise ValueError('模型没有可预览网格。')
    center=(points.min(0)+points.max(0))/2;scale=(size*.85)/max(float(np.ptp(points,axis=0).max()),.001)
    paths=[]
    for label,horizontal,depth in (('正面',(1,0,0),(0,-1,0)),('侧面',(0,1,0),(1,0,0)),('背面',(-1,0,0),(0,1,0))):
        rgba=np.zeros((size,size,4),dtype=np.uint8);zbuffer=np.full((size,size),-np.inf);work=0
        for mesh,texture in zip(model['meshes'],textures):
            vertices=np.asarray(mesh['vertices']);p=vertices-center
            projected=np.column_stack((p@horizontal*scale+size/2,size/2-p[:,2]*scale,p@depth))
            uv=np.asarray(mesh['uv']);tex=np.asarray(texture) if texture is not None else None
            for vi,ti in mesh['faces']:
                for edge in range(1,len(vi)-1):
                    indices=[0,edge,edge+1];triangle=projected[[vi[i] for i in indices]];a,b,c=triangle
                    x0,y0=np.maximum(np.floor(triangle[:,:2].min(0)).astype(int),0);x1,y1=np.minimum(np.ceil(triangle[:,:2].max(0)).astype(int),size-1)
                    if x1<x0 or y1<y0:continue
                    work+=(x1-x0+1)*(y1-y0+1)
                    if work>100_000_000:raise ValueError('模型参考预览复杂度超出限制，请先选择单件模型。')
                    denominator=(b[1]-c[1])*(a[0]-c[0])+(c[0]-b[0])*(a[1]-c[1])
                    if abs(denominator)<1e-9:continue
                    yy,xx=np.mgrid[y0:y1+1,x0:x1+1];xx=xx+.5;yy=yy+.5
                    w0=((b[1]-c[1])*(xx-c[0])+(c[0]-b[0])*(yy-c[1]))/denominator
                    w1=((c[1]-a[1])*(xx-c[0])+(a[0]-c[0])*(yy-c[1]))/denominator;w2=1-w0-w1
                    z=w0*a[2]+w1*b[2]+w2*c[2];area=zbuffer[y0:y1+1,x0:x1+1]
                    mask=(w0>=-1e-6)&(w1>=-1e-6)&(w2>=-1e-6)&(z>area)
                    if not mask.any():continue
                    if tex is not None:
                        coords=uv[[ti[i] for i in indices]];u=w0*coords[0,0]+w1*coords[1,0]+w2*coords[2,0];v=w0*coords[0,1]+w1*coords[1,1]+w2*coords[2,1]
                        colors=tex[np.clip((v*len(tex)).astype(int),0,len(tex)-1),np.clip((u*tex.shape[1]).astype(int),0,tex.shape[1]-1)].copy()
                    else:colors=np.full((*xx.shape,4),190,dtype=np.uint8);colors[:,:,3]=255
                    face=vertices[[vi[i] for i in indices]];normal=np.cross(face[1]-face[0],face[2]-face[0]);length=np.linalg.norm(normal)
                    brightness=.65+.35*abs(float(normal@np.array(depth))/length) if length>0 else 1
                    colors[:,:,:3]=(colors[:,:,:3]*brightness).astype(np.uint8);mask&=colors[:,:,3]>0
                    rgba[y0:y1+1,x0:x1+1][mask]=colors[mask];area[mask]=z[mask]
        path=folder/(label+'.png');Image.fromarray(rgba).save(path);paths.append(str(path))
    return paths


def preview(app,root,path,result):
    from resource_catalog import safe_file
    model=decode(path.read_bytes())
    result.update(structure={k:v for k,v in model.items() if k not in ('meshes',)},mesh_count=len(model['meshes']),status='structure_decoded',visual_inspection=False)
    workspace=app.root/'resource-previews';folder=workspace/'model-references'/result['sha256'];folder.mkdir(parents=True,exist_ok=True)
    lines=['mtllib material.mtl'];materials=[];offset=uv_offset=1;missing=[];textures=[];images=[]
    for i,mesh in enumerate(model['meshes']):
        materials.append(f'newmtl material{i}\nKd 0.65 0.65 0.65\n')
        requested=mesh['texture'].replace('\\','/')
        from chat_attachments import relative_name
        relative_name(requested)
        candidates=[path.parent/requested,path.parent/Path(requested).with_suffix('.ozj'),path.parent/Path(requested).with_suffix('.ozt')]
        texture=next((p for p in candidates if p.is_file()),None)
        if texture:
            texture=safe_file(root,texture.relative_to(root).as_posix());image=texture_image(texture);target=folder/f'texture{i}.png';image.save(target)
            materials[-1]+=f'map_Kd texture{i}.png\n';textures.append(dict(path=texture.relative_to(root).as_posix(),sha256=hashlib.sha256(texture.read_bytes()).hexdigest()))
            images.append(image)
        else:missing.append(requested);images.append(None)
        lines.extend((f'o mesh{i}',f'usemtl material{i}'))
        lines.extend('v '+' '.join(format(n,'.9g') for n in v) for v in mesh['vertices'])
        lines.extend(f'vt {u:.9g} {1-v:.9g}' for u,v in mesh['uv'])
        lines.extend('f '+' '.join(f'{v+offset}/{t+uv_offset}' for v,t in zip(vi,ti)) for vi,ti in mesh['faces'])
        offset+=len(mesh['vertices']);uv_offset+=len(mesh['uv'])
    source=folder/'reference.obj';source.write_text('\n'.join(lines),encoding='utf-8');(folder/'material.mtl').write_text('\n'.join(materials),encoding='utf-8')
    views=folder/'views';views.mkdir(exist_ok=True)
    paths=render_views(model,images,views)
    result.update(status='preview_ready',preview_files=paths,texture_sources=textures,missing_textures=missing,
                  note='真实网格在第一个动作的第0帧预览；不是游戏运行截图，也未验收全部动画。缺失贴图会明确列出。')
    return result
