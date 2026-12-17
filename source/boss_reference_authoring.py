"""Reference-specific, editable contour model and real pixel projection.

This is manually interpreted modeling data, not an image-to-3D model. The
approved orthographic sheet supplies actual diffuse pixels and explicit named
contours; neither reference fidelity nor game acceptance is asserted here.
"""
import hashlib
import json
import math
from pathlib import Path

from PIL import Image
import numpy as np

SCALE=3.4/1400
FRONT_CENTER=600
GROUND=1450
REFERENCE_PIXELS=None


def world(x,y,depth):return [(x-FRONT_CENTER)*SCALE,depth,(GROUND-y)*SCALE]


def uv(position,back=False):
    x,depth,z=position
    pixel_x=FRONT_CENTER+x/SCALE
    if back:pixel_x=2480-x/SCALE
    pixel_y=GROUND-z/SCALE
    return [max(0,min(1,pixel_x/3072)),max(0,min(1,1-pixel_y/1536))]


def face_uv(position,outline,back=False):
    x,depth,z=position;px=FRONT_CENTER+x/SCALE;py=GROUND-z/SCALE
    if REFERENCE_PIXELS is not None:
        # Tiny faces/fingers often fall on the gray sheet around the silhouette.
        # Sample the closest actual rock pixel inside this part, keeping source
        # pixels rather than substituting generic noise or painting a fake color.
        for _ in range(7):
            sample_x=int(max(0,min(3071,2480-(px-600) if back else px)));sample_y=int(max(0,min(1535,py)))
            pixel=REFERENCE_PIXELS[sample_y,sample_x].astype(int)
            gray=(int(pixel.max())-int(pixel.min())<13 and 62<int(pixel.mean())<155)
            if not gray:break
            cx=sum(p[0] for p in outline)/len(outline);cy=sum(p[1] for p in outline)/len(outline)
            px=px*.8+cx*.2;py=py*.8+cy*.2
    return [(2480-(px-600) if back else px)/3072,1-py/1536]


def side_uv(position):
    x,depth,z=position
    # The middle orthographic view is consumed on depth-facing surfaces.
    return [max(0,min(1,(1515+depth*400)/3072)),max(0,min(1,1-(GROUND-z/SCALE)/1536))]


def shape(name,outline,depth,thickness,bone):
    # Correct the first blockout's narrow legs against measured front landmarks:
    # left thigh ~x400, knee ~x355, foot ~x300 on the source sheet.
    if bone.startswith(('thigh_','calf_','foot_')):
        shift={'thigh':-65,'calf':-97,'foot':-130}[bone.split('_')[0]]
        if bone.endswith('_R'):shift=-shift
        center=sum(p[0] for p in outline)/len(outline)
        outline=[(center+(x-center)*1.22+shift,y) for x,y in outline]
    if name=='ChestShell' or name.startswith('ChestArmor'):
        outline=[(600+(x-600)*1.22,y) for x,y in outline]
    if REFERENCE_PIXELS is not None:return sculpted_shape(name,outline,depth,thickness,bone)
    front=[world(x,y,depth) for x,y in outline]
    count=len(outline);cx=sum(p[0] for p in front)/count;cz=sum(p[2] for p in front)/count
    # Four irregular rings produce a faceted solid, rather than a planar cutout
    # extruded a constant distance. The widest ring retains traced silhouette.
    rings=[]
    for ring,(scale,offset) in enumerate([(.56,-.075),(.91,0),(1,thickness*.31),(.66,thickness)]):
        rings.extend([[cx+(p[0]-cx)*scale,depth+offset+math.sin(i*2.7+ring)*min(.027,thickness*.1),cz+(p[2]-cz)*scale] for i,p in enumerate(front)])
    vertices=rings+[[cx,depth-.12,cz],[cx,depth+thickness+.035,cz]]
    faces=[];uvs=[]
    for i in range(count):
        j=(i+1)%count
        entries=[([j,i,count*4],'front'),([count*3+i,count*3+j,count*4+1],'back')]
        for ring in range(3):
            entries.extend([([ring*count+i,ring*count+j,(ring+1)*count+j],'front' if ring==0 else 'side'),
                ([ring*count+i,(ring+1)*count+j,(ring+1)*count+i],'front' if ring==0 else 'side')])
        for face,view in entries:
            faces.append(face);uvs.extend((side_uv(vertices[index]) if view=='side' else uv(vertices[index],view=='back')) for index in face)
    return dict(name='YZ_'+name,vertices=vertices,faces=faces,uvs=uvs,material='YZ_ReferenceDiffuse',bone=bone)


def sculpted_shape(name,outline,depth,thickness,bone):
    """Tessellated, rounded volume with measured reference luminance relief.

    Shape depth is authored, not recovered from pixels. Reference luminance
    controls only small surface relief, with that distinction kept in evidence.
    """
    import cv2
    polygon=np.array(outline,dtype='float32');left,top=np.floor(polygon.min(axis=0)).astype(int)-2
    right,bottom=np.ceil(polygon.max(axis=0)).astype(int)+2
    points=[tuple(map(float,p)) for p in outline];spacing=25
    for y in range(top+spacing,bottom,spacing):
        for x in range(left+spacing,right,spacing):
            if cv2.pointPolygonTest(polygon,(float(x),float(y)),True)>7:points.append((float(x),float(y)))
    subdiv=cv2.Subdiv2D((int(left),int(top),int(right-left+1),int(bottom-top+1)))
    for point in points:subdiv.insert(point)
    lookup={(round(p[0],3),round(p[1],3)):i for i,p in enumerate(points)}
    triangles=[]
    for triangle in subdiv.getTriangleList():
        corners=[(round(float(triangle[i]),3),round(float(triangle[i+1]),3)) for i in (0,2,4)]
        if not all(p in lookup for p in corners):continue
        center=tuple(map(float,np.mean(np.array(corners),axis=0)))
        if cv2.pointPolygonTest(polygon,center,False)>=0:triangles.append([lookup[p] for p in corners])
    cx=float(polygon[:,0].mean());cy=float(polygon[:,1].mean());radius=max(1,min(right-left,bottom-top)/2)
    vertices=[]
    for back in (False,True):
        for x,y in points:
            dist=max(0,cv2.pointPolygonTest(polygon,(x,y),True));roundness=min(1,dist/(radius*.7))**.55
            sample_x=int(max(0,min(3071,2480-(x-600) if back else x)))
            sample_y=int(max(0,min(1535,y)))
            pixel=REFERENCE_PIXELS[sample_y,sample_x].astype(float);luminance=float(pixel.mean())/255
            relief=(luminance-.32)*min(.09,thickness*.25)
            d=depth+thickness*(.45+.55*roundness) if back else depth+.13*(1-roundness)-relief
            vertices.append(world(x,y,d))
    count=len(points);faces=[];uvs=[]
    for triangle in triangles:
        for face,back in [(triangle[::-1],False),([i+count for i in triangle],True)]:
            faces.append(face);uvs.extend(face_uv(vertices[i],outline,back) for i in face)
    for i in range(len(outline)):
        j=(i+1)%len(outline)
        face=[i,j,j+count,i+count];faces.append(face);uvs.extend(face_uv(vertices[k],outline,False) for k in face)
    return dict(name='YZ_'+name,vertices=vertices,faces=faces,uvs=uvs,material='YZ_ReferenceDiffuse',bone=bone)


def mirrored(name,outline,depth,thickness,leftbone,rightbone):
    return [shape(name+'_L',outline,depth,thickness,leftbone),
        shape(name+'_R',[(1200-x,y) for x,y in outline][::-1],depth,thickness,rightbone)]


def meshes():
    pieces=[]
    def add(name,outline,depth,thickness,bone):pieces.append(shape(name,outline,depth,thickness,bone))
    def pair(name,outline,depth,thickness,l,r):pieces.extend(mirrored(name,outline,depth,thickness,l,r))
    add('Pelvis',[(487,690),(600,669),(713,690),(701,830),(647,920),(600,899),(553,920),(499,830)],-.18,.46,'root')
    add('ChestShell',[(417,320),(487,282),(600,304),(713,282),(783,320),(755,560),(690,675),(600,740),(510,675),(445,560)],-.24,.60,'chest')
    # Separate chevron rows expose the approved chest core instead of a plain disk.
    for row,(top,width) in enumerate([(340,154),(421,137),(505,110),(583,88),(658,71)]):
        pair('ChestArmor'+str(row),[(600-width,top),(572,top+28),(568,top+66),(600-width+18,top+89),(600-width-30,top+46)],-.34-row*.004,.105,'chest','chest')
    add('Face',[(550,190),(583,140),(615,145),(653,195),(648,271),(620,321),(580,321),(552,270)],-.33,.36,'head')
    for row,top in enumerate((184,221,260,291)):
        pair('FaceRidge'+str(row),[(550,top),(581,top+11),(599,top+32),(581,top+39),(552,top+24)],-.405,.06,'head','head')
    add('Crown',[(567,159),(584,108),(604,94),(624,136),(636,170),(605,201)],-.27,.23,'head')
    for i,(cx,cy,w,h) in enumerate([(344,365,77,95),(303,330,42,91),(253,372,47,108),(383,302,47,70)]):
        pair('ShoulderPlate'+str(i),[(cx-w,cy+h*.45),(cx-w*.4,cy-h),(cx+w*.35,cy-h*.8),(cx+w,cy+h*.15),(cx,cy+h)],-.27-i*.01,.32,'upper_arm_L','upper_arm_R')
    for i,(cx,cy) in enumerate([(261,261),(303,237),(359,273)]):
        pair('ShoulderSpur'+str(i),[(cx-52,cy+125),(cx-39,cy+31),(cx,cy-45),(cx+47,cy+46),(cx+40,cy+100)],-.05,.30,'upper_arm_L','upper_arm_R')
    pair('UpperArm',[(263,445),(341,431),(406,504),(389,607),(315,663),(238,590)],-.14,.43,'upper_arm_L','upper_arm_R')
    pair('ElbowJoint',[(230,581),(279,570),(309,621),(277,673),(230,650),(214,610)],-.16,.35,'forearm_L','forearm_R')
    pair('Forearm',[(199,582),(260,570),(304,660),(288,791),(240,872),(152,812),(137,702)],-.27,.45,'forearm_L','forearm_R')
    for i,(cx,cy) in enumerate([(187,651),(232,699),(173,755)]):
        pair('GauntletPlate'+str(i),[(cx-39,cy+47),(cx-25,cy-59),(cx+15,cy-77),(cx+42,cy-10),(cx+15,cy+50)],-.43,.14,'forearm_L','forearm_R')
    # Overlapping small slabs follow the directional reference scales; these
    # provide real geometry in profile rather than diffuse-only painted armor.
    for side in ('L','R'):
        sign=1 if side=='L' else -1
        for row in range(4):
            for column in range(2):
                cx=448+column*49+row*11;cy=364+row*61
                outline=[(cx-42,cy-18),(cx-18,cy-43),(cx+39,cy-7),(cx+37,cy+20),(cx-3,cy+40),(cx-38,cy+11)]
                if side=='R':outline=[(1200-x,y) for x,y in outline][::-1]
                add('ChestScale_'+side+str(row)+str(column),outline,-.405-row*.006,.085,'chest')
        for row in range(3):
            cx=246-row*13;cy=658+row*55
            outline=[(cx-41,cy+33),(cx-34,cy-29),(cx+7,cy-45),(cx+42,cy-5),(cx+26,cy+43)]
            if side=='R':outline=[(1200-x,y) for x,y in outline][::-1]
            add('ForearmScale_'+side+str(row),outline,-.47,.09,'forearm_'+side)
    pair('Palm',[(143,824),(215,841),(235,891),(212,960),(152,968),(118,925)],-.22,.36,'hand_L','hand_R')
    for finger in range(4):
        x=124+finger*24;y=920+abs(finger-1)*12
        pair('Finger'+str(finger),[(x-10,y),(x+10,y),(x+11,y+53),(x+21,y+75),(x+9,y+91),(x-9,y+67)],-.24,.15,'hand_L','hand_R')
    pair('Thumb',[(217,863),(242,888),(250,936),(233,967),(217,945),(224,912),(205,893)],-.3,.14,'hand_L','hand_R')
    pair('Thigh',[(464,773),(553,813),(540,955),(508,1045),(439,1049),(407,969),(419,849)],-.08,.49,'thigh_L','thigh_R')
    pair('ThighArmor',[(433,824),(469,779),(514,831),(516,920),(483,1019),(439,998),(423,923)],-.28,.14,'thigh_L','thigh_R')
    pair('Shin',[(420,1030),(503,1023),(522,1115),(499,1277),(454,1349),(391,1291),(391,1151)],-.12,.45,'calf_L','calf_R')
    pair('KneeShield',[(423,1021),(464,983),(505,1025),(515,1098),(466,1166),(412,1108)],-.39,.16,'calf_L','calf_R')
    pair('ShinBlade',[(403,1125),(440,1134),(469,1235),(455,1339),(410,1303),(390,1227)],-.35,.16,'calf_L','calf_R')
    pair('AnkleJoint',[(424,1287),(473,1280),(497,1348),(457,1381),(419,1360)],-.14,.40,'foot_L','foot_R')
    pair('Foot',[(404,1329),(475,1339),(518,1394),(519,1445),(368,1445),(353,1415)],-.43,.64,'foot_L','foot_R')
    for toe in range(3):
        x=367+toe*43
        pair('Toe'+str(toe),[(x,1384),(x+28,1376),(x+38,1438),(x-4,1439)],-.55,.15,'foot_L','foot_R')
    # Horns are separate curved tapered volumes, with a distinct hooked silhouette.
    for side in ('L','R'):
        points=[(544,218),(479,214),(430,185),(414,136),(428,88),(462,43),(489,18)]
        radii=[25,31,30,24,17,10,1]
        if side=='R':points=[(1200-x,y) for x,y in points]
        vertices=[];rings=8
        for (x,y),radius in zip(points,radii):
            for i in range(rings):
                angle=i*math.tau/rings;vertices.append(world(x+radius*math.cos(angle),y+radius*.3*math.cos(angle),-.05+radius*SCALE*math.sin(angle)))
        faces=[];uvs=[]
        for ring in range(len(points)-1):
            for i in range(rings):
                face=[ring*rings+i,ring*rings+(i+1)%rings,(ring+1)*rings+(i+1)%rings,(ring+1)*rings+i]
                faces.append(face);uvs.extend(uv(vertices[k]) for k in face)
        pieces.append(dict(name='YZ_Horn_'+side,vertices=vertices,faces=faces,uvs=uvs,material='YZ_ReferenceDiffuse',bone='head'))
    # Dorsal blades provide a real side/back silhouette, not painted decoration.
    for i,(z,width,depth) in enumerate([(2.92,.14,.48),(2.68,.17,.61),(2.40,.18,.68),(2.12,.16,.59),(1.86,.13,.50)]):
        vertices=[[-width,.22,z-.13],[width,.22,z-.13],[0,depth,z+.25],[0,.25,z+.19],[0,.18,z-.23]]
        faces=[[0,1,2],[1,3,2],[3,0,2],[0,3,4],[3,1,4],[1,0,4]]
        pieces.append(dict(name='YZ_DorsalBlade'+str(i),vertices=vertices,faces=faces,
            uvs=[uv(vertices[k],True) for face in faces for k in face],material='YZ_ReferenceDiffuse',bone='chest'))
    return pieces


def rig_data():
    # Rigid rock armor can reuse the existing validated action mathematics, not
    # its rejected shape recipe. Rest bone locations are retargeted to contours.
    from qijimu_bmd import Golem,ACTIONS,KEYS
    g=Golem();positions=[(600,804,0),(600,542,0),(600,266,0)]
    for side in (-1,1):
        positions.extend([(600+side*253,420,0),(600+side*340,632,0),(600+side*424,880,0),
            (600+side*181,826,0),(600+side*229,1047,0),(600+side*278,1332,0)])
    heads=[]
    for i,(x,y,depth) in enumerate(positions):
        head=[v*100 for v in world(x,y,depth)];heads.append(head)
        parent=g.bones[i]['parent'];g.bones[i]['pos']=__import__('numpy').array(head if parent<0 else [head[k]-heads[parent][k] for k in range(3)])
    return dict(bones=[dict(name=b['name'],parent=b['parent'],pos=b['pos'].tolist()) for b in g.bones],actions=ACTIONS,keys=KEYS,
        poses=[[[[p.tolist() for p in pos],rot.tolist()] for pos,rot in [g.pose(a,k) for k in range(KEYS)]] for a in range(len(ACTIONS))])


def prepare(root,reference):
    global REFERENCE_PIXELS
    root=Path(root);root.mkdir(parents=True,exist_ok=True);reference=Path(reference)
    with Image.open(reference) as image:
        if image.size!=(3072,1536):raise ValueError('This contour specification belongs to the approved 3072x1536 sheet only')
        # Real full-sheet bytes are sampled via projection UVs, not a generic
        # procedural rock texture. The original remains unchanged.
        REFERENCE_PIXELS=np.array(image.convert('RGB'))
        atlas=image.convert('RGB').resize((1024,512),Image.Resampling.LANCZOS)
        atlas.save(root/'reference-diffuse.png',optimize=True)
    texture=root/'reference-diffuse.png';source_sha=hashlib.sha256(reference.read_bytes()).hexdigest()
    evidence=dict(schema=1,source=str(reference),source_sha256=source_sha,atlas_sha256=hashlib.sha256(texture.read_bytes()).hexdigest(),
        atlas_size=[1024,512],pixel_operation='RGB Lanczos downsample of complete approved sheet',
        geometry_source='named hand-interpreted front contours, Delaunay surface tessellation, authored rounded depth and minor measured reference-luminance relief; dorsal volumes',
        uv='explicit front/back orthographic projection into actual reference diffuse pixels',
        image_to_mesh=False,automatic_reconstruction=False,geometry_parts=len(meshes()),engine_verified=False,
        limitations=['Side surfaces need independent UV painting/reprojection review','Sheet contains baked lighting; not a PBR texture','Reference silhouette and source pixels do not prove 3D fidelity'])
    (root/'reference-consumption.json').write_text(json.dumps(evidence,ensure_ascii=False,indent=2),encoding='utf-8')
    return evidence
