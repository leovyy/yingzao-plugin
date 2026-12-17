"""Reference-directed solid creature anatomy; independent per-part UV islands.

The sheet supplies rock/core texture samples, never a full-body projection.
Volumes are explicitly authored in all three axes, including continuous joints.
"""
import hashlib,json,math
from pathlib import Path
import numpy as np
from PIL import Image


def texture(root,reference):
    root=Path(root);im=Image.open(reference).convert('RGB')
    # Fixed source rock faces, with no background or silhouette-edge sampling.
    patches=[(287,304,332,349),(358,405,403,450),(460,510,505,555),(464,863,509,908),
             (244,694,289,739),(377,1185,422,1230),(2340,430,2385,475),(2591,520,2636,565)]
    atlas=Image.new('RGB',(1024,1024))
    for i in range(64):
        patch=im.crop(patches[i%len(patches)]).resize((128,128),Image.Resampling.LANCZOS)
        pixels=np.array(patch).astype(float)
        # Reduce baked hot spots in rock-only islands; the independently named
        # molten material retains the approved source color.
        luma=pixels.mean(axis=2,keepdims=True);pixels=pixels*.35+luma*.65
        # Equalize local illumination without introducing a generic replacement
        # texture: preserve measured high-frequency rock detail, normalize mean.
        mean=float(luma.mean());pixels=(pixels-mean)*1.22+69
        pixels=np.clip(pixels,28,118).astype('uint8');patch=Image.fromarray(pixels)
        if i%2:patch=patch.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
        atlas.paste(patch,((i%8)*128,(i//8)*128))
    atlas.save(root/'volume-rock.png',optimize=True)
    core=im.crop((565,392,634,460)).resize((256,256),Image.Resampling.LANCZOS)
    core.save(root/'volume-core.png',optimize=True)
    evidence=dict(source_sha256=hashlib.sha256(Path(reference).read_bytes()).hexdigest(),
        texture_method='explicit rock/core crops; per-volume UV islands; no full body front/side projection',
        patch_rects=patches,reference_reconstruction=False,geometry_method='authored continuous 3D anatomy and independent radial thick rock volumes')
    (root/'volume-reference-consumption.json').write_text(json.dumps(evidence,indent=2),encoding='utf-8')
    return {name:hashlib.sha256((root/file).read_bytes()).hexdigest() for name,file in [('YZ_VolumeRock','volume-rock.png'),('YZ_VolumeCore','volume-core.png')]}


class Builder:
    def __init__(self):self.parts=[]
    def add(self,name,vertices,faces,coords,bone,core=False):
        tile=len(self.parts)%64;ox=(tile%8)/8;oy=(tile//8)/8
        uv=[]
        for face in faces:
            for index in face:
                u,v=coords[index];uv.append([u,v] if core else [ox+.004+u*.117,oy+.004+v*.117])
        self.parts.append(dict(name='YZ_Volume_'+name,vertices=vertices,faces=faces,uvs=uv,
            material='YZ_VolumeCore' if core else 'YZ_VolumeRock',bone=bone))
    def stone(self,name,center,size,bone,rotation=0,core=False,detail=10):
        # Closed faceted volume with coherent ring radii; UV seam duplicated.
        cx,cy,cz=center;sx,sy,sz=size;vertices=[];coords=[];lat=6;lon=detail
        cr,sr=math.cos(rotation),math.sin(rotation)
        for j in range(lat+1):
            phi=math.pi*j/lat
            for i in range(lon+1):
                theta=math.tau*i/lon;noise=1+.065*math.sin((i%lon)*5.1+j*6.4+len(self.parts))
                taper=(.65+.35*math.sin(phi/2)) if core else 1
                x=math.sin(phi)*math.cos(theta)*sx*noise*taper;y=math.sin(phi)*math.sin(theta)*sy*noise
                vertices.append([cx+x*cr-y*sr,cy+x*sr+y*cr,cz+math.cos(phi)*sz*noise]);coords.append([i/lon,j/lat])
        faces=[]
        for j in range(lat):
            for i in range(lon):
                a=j*(lon+1)+i;b=a+1;c=a+lon+1;d=c+1
                if j>0:faces.append([a,c,b])
                if j<lat-1:faces.append([b,c,d])
        self.add(name,vertices,faces,coords,bone,core)
    def slab(self,name,center,size,bone,angle=0,core=False):
        # Six-sided irregular thick diamond with beveled rim and raised ridge.
        outline=[(-.95,.55),(-.35,1),(.65,.65),(1,-.1),(.35,-1),(-.8,-.45)]
        vertices=[];coords=[];sx,sy,sz=size;cx,cy,cz=center;cr,sr=math.cos(angle),math.sin(angle)
        for scale,depth in [(0.68,-1),(1,-.45),(.80,.65)]:
            for x,z in outline:
                x*=sx*scale;y=sy*depth
                vertices.append([cx+x*cr-y*sr,cy+x*sr+y*cr,cz+z*sz*scale]);coords.append([.5+x/(sx*2.2),.5+z*.42])
        vertices.extend([[cx,cy-sy*1.25,cz+.08*sz],[cx,cy+sy,cz]]);coords.extend([[.5,.5],[.5,.5]])
        faces=[]
        for i in range(6):
            k=(i+1)%6;faces.extend([[k,i,18],[12+i,12+k,19]])
            for ring in range(2):faces.extend([[ring*6+i,ring*6+k,(ring+1)*6+k],[ring*6+i,(ring+1)*6+k,(ring+1)*6+i]])
        self.add(name,vertices,faces,coords,bone,core)
    def horn(self,name,points,radii,bone):
        vertices=[];coords=[];n=12
        for i,(point,radius) in enumerate(zip(points,radii)):
            p=np.array(point);axis=np.array(points[min(i+1,len(points)-1)])-np.array(points[max(0,i-1)]);axis=axis/np.linalg.norm(axis)
            ref=np.array((0,1,0)) if abs(axis[1])<.9 else np.array((1,0,0));a=np.cross(axis,ref);a/=np.linalg.norm(a);b=np.cross(axis,a)
            for j in range(n+1):
                theta=j*math.tau/n;vertices.append((p+radius*(math.cos(theta)*a+math.sin(theta)*b)).tolist());coords.append([j/n,i/(len(points)-1)])
        faces=[]
        for i in range(len(points)-1):
            for j in range(n):
                a=i*(n+1)+j;c=a+n+1;faces.extend([[a,c,a+1],[a+1,c,c+1]])
        self.add(name,vertices,faces,coords,bone)


def meshes():
    b=Builder()
    # Continuous load-bearing inner body, all joints physically overlap.
    b.stone('Pelvis',(0,.025,1.55),(.40,.30,.38),'root')
    b.stone('Abdomen',(0,.02,1.98),(.47,.31,.48),'chest')
    b.stone('Thorax',(0,.04,2.53),(.69,.39,.54),'chest')
    b.stone('Trapezius',(0,.075,2.91),(.49,.34,.25),'chest')
    b.stone('Neck',(0,.025,3.03),(.25,.24,.27),'head')
    b.stone('Skull',(0,-.015,3.22),(.235,.205,.285),'head')
    b.slab('Jaw',(0,-.195,3.04),(.20,.075,.14),'head')
    b.slab('Brow',(0,-.23,3.29),(.25,.055,.095),'head')
    b.slab('Muzzle',(0,-.23,3.15),(.115,.035,.12),'head')
    b.slab('Forehead',(0,-.19,3.39),(.13,.07,.17),'head')
    # Recessed molten heart sits inside a ring of thick encircling armor.
    b.stone('Heart',(0,-.425,2.64),(.16,.145,.215),'chest',core=True,detail=20)
    for k in range(8):
        theta=k*math.tau/8
        b.stone('HeartRim'+str(k),(.205*math.cos(theta),-.455,2.64+.245*math.sin(theta)),(.085,.10,.105),'chest',detail=8)
    for i in range(4):b.slab('AbdominalPlate'+str(i),(0,-.30,2.25-i*.19),(.245-i*.022,.08,.15),'chest' if i<3 else 'root')
    for side in (-1,1):
        tag='L' if side<0 else 'R'
        b.stone('Shoulder_'+tag,(side*.74,.04,2.80),(.35,.36,.34),'upper_arm_'+tag)
        b.stone('Arm_'+tag,(side*.88,.02,2.43),(.27,.28,.40),'upper_arm_'+tag)
        b.stone('Elbow_'+tag,(side*1.00,.015,2.12),(.23,.24,.25),'forearm_'+tag)
        b.stone('Forearm_'+tag,(side*1.08,-.015,1.86),(.28,.29,.39),'forearm_'+tag)
        b.stone('Wrist_'+tag,(side*1.15,-.035,1.53),(.19,.20,.22),'hand_'+tag)
        b.stone('Palm_'+tag,(side*1.18,-.04,1.34),(.22,.19,.26),'hand_'+tag)
        for i in range(4):
            x=side*(1.02+i*.105)
            b.horn('Finger_'+tag+str(i),[(x,-.075,1.25),(x,-.11,1.10),(x-side*.03,-.16,1.01)],[.058,.053,.022],'hand_'+tag)
        b.horn('Thumb_'+tag,[(side*.98,-.08,1.42),(side*.90,-.15,1.27),(side*.91,-.21,1.17)],[.075,.065,.025],'hand_'+tag)
        b.stone('Hip_'+tag,(side*.36,.04,1.52),(.28,.29,.32),'thigh_'+tag)
        b.stone('Thigh_'+tag,(side*.45,.04,1.18),(.28,.30,.42),'thigh_'+tag)
        b.stone('Knee_'+tag,(side*.54,-.015,.87),(.235,.255,.24),'calf_'+tag)
        b.stone('Calf_'+tag,(side*.60,.025,.57),(.25,.27,.37),'calf_'+tag)
        b.stone('Ankle_'+tag,(side*.64,-.005,.28),(.205,.21,.24),'foot_'+tag)
        b.stone('Foot_'+tag,(side*.67,-.18,.14),(.29,.43,.17),'foot_'+tag)
        for i in range(3):b.stone('Toe_'+tag+str(i),(side*(.47+i*.19),-.47,.115),(.10,.17,.115),'foot_'+tag)
        # Broad directional armor wraps chest and side; no horizontal thin bars.
        for row in range(3):
            z=2.91-row*.27
            b.slab('Pectoral_'+tag+str(row),(side*(.40-row*.055),-.30,z),(.29,.105,.225),'chest',angle=side*.28)
            b.slab('Flank_'+tag+str(row),(side*(.59-row*.07),-.02,z-.10),(.20,.17,.24),'chest',angle=side*1.0)
            b.stone('BackPlate_'+tag+str(row),(side*(.31-row*.02),.325,z-.04),(.36,.19,.27),'chest',detail=10)
        for i in range(3):
            b.slab('ShoulderRock_'+tag+str(i),(side*(.61+i*.135),-.04,3.00-i*.07),(.23,.22,.34),'upper_arm_'+tag,angle=side*.2)
        for i in range(3):
            x=side*(.73+i*.13)
            b.horn('ShoulderSpine_'+tag+str(i),[(x,.08,2.98),(x+side*.06,.11,3.23-i*.03),(x+side*.11,.13,3.38-i*.07)],[.14,.09,0.005],'upper_arm_'+tag)
        for row in range(3):
            b.slab('Gauntlet_'+tag+str(row),(side*(1.03+row*.035),-.22,2.11-row*.19),(.23,.13,.23),'forearm_'+tag,angle=side*.1)
            b.slab('LegPlate_'+tag+str(row),(side*(.43+row*.075),-.23,1.38-row*.38),(.235,.12,.29),'thigh_'+tag if row==0 else 'calf_'+tag,angle=side*.12)
        horn_points=[];horn_radii=[]
        for k in range(13):
            t=k/12;angle=-math.pi*.60+t*math.pi*1.00
            x=.34+.24*math.cos(angle);z=3.53+.27*math.sin(angle)
            horn_points.append((side*x,.01+.025*t,z));horn_radii.append(.14*(1-t)**.85+.002)
        b.horn('Horn_'+tag,horn_points,horn_radii,'head')
        b.slab('Eye_'+tag,(side*.10,-.269,3.235),(.073,.012,.012),'head',angle=side*-.15,core=True)
        b.slab('Cheek_'+tag,(side*.18,-.225,3.14),(.105,.055,.15),'head',angle=side*.25)
        # Small individually authored flakes follow the limb forms, unlike
        # repeating horizontal chest bars or floating disconnected parts.
        for row in range(3):
            b.slab('ArmScale_'+tag+str(row),(side*(.91+row*.055),-.20,2.49-row*.25),(.14,.055,.16),'upper_arm_'+tag if row<2 else 'forearm_'+tag,angle=side*.25)
            b.slab('SideScale_'+tag+str(row),(side*(.58-row*.05),-.20,2.58-row*.22),(.17,.06,.17),'chest',angle=side*.45)
    # Three-dimensional dorsal ridge: tapered closed rocks with real cross-section.
    for i in range(6):
        z=3.10-i*.25;depth=.32+(1-i/7)*.15
        b.stone('DorsalRoot'+str(i),(0,.35,z),(.19,.20,.24),'chest')
        b.horn('DorsalSpine'+str(i),[(0,.32,z-.08),(0,depth+.18,z+.03),(0,depth+.32,z+.24)],[.18,.15,.006],'chest')
    return b.parts
