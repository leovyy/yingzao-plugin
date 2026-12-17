"""Explicit matrix retarget from the owner's existing Blue Golem BMD.

Retains source hierarchy/index order/action indices, maps skeletal landmarks to
the new authored body's proportions, and preserves locked-root declarations.
"""
import math
import numpy as np
from bmd_skeleton import world

ALIASES={'root':'Bip01 Pelvis','chest':'Bip01 Spine1','head':'Bip01 Head',
 'upper_arm_L':'Bip01 R UpperArm','forearm_L':'Bip01 R Forearm','hand_L':'Bip01 R Hand',
 'thigh_L':'Bip01 R Thigh','calf_L':'Bip01 R Calf','foot_L':'Bip01 R Foot',
 'upper_arm_R':'Bip01 L UpperArm','forearm_R':'Bip01 L Forearm','hand_R':'Bip01 L Hand',
 'thigh_R':'Bip01 L Thigh','calf_R':'Bip01 L Calf','foot_R':'Bip01 L Foot'}


def euler(r):
    y=math.asin(max(-1,min(1,-r[2,0])));c=math.cos(y)
    if abs(c)>1e-7:return [math.atan2(r[2,1],r[2,2]),y,math.atan2(r[1,0],r[0,0])]
    return [math.atan2(-r[1,2],r[1,1]),y,0]


def retarget(skeleton):
    source_rest=world(skeleton);source_names=[b['name'] for b in skeleton['bones']]
    idx={name:i for i,name in enumerate(source_names)}
    # Source's named L side is positive X; target display L is negative X.
    # Preserve source matrix handedness; map semantics explicitly without mirror.
    landmarks={'Bip01':(0,0,155),'Bip01 Pelvis':(0,0,155),'Bip01 Spine':(0,0,195),
        'Bip01 Spine1':(0,0,248),'Bip01 Neck':(0,0,300),'Bip01 Head':(0,0,318)}
    for native,sign in [('L',1),('R',-1)]:
        for part,point in [('Clavicle',(.40,0,2.89)),('UpperArm',(.74,0,2.80)),('Forearm',(1.00,0,2.12)),
            ('Hand',(1.15,-.03,1.53)),('Thigh',(.36,.04,1.52)),('Calf',(.54,-.01,.87)),('Foot',(.64,0,.28)),('Toe0',(.67,-.40,.12))]:
            landmarks['Bip01 '+native+' '+part]=(point[0]*100*sign,point[1]*100,point[2]*100)
    # Retain helper/hook bones as transformed child-relative offsets, instead
    # of discarding source indices or guessing that ObjectNN is a named limb.
    target=[]
    scale=1.55
    for i,bone in enumerate(skeleton['bones']):
        name=bone['name'];parent=bone['parent']
        if name in landmarks:position=np.array(landmarks[name],float)
        elif parent>=0:position=target[parent]+(source_rest[i][:3,3]-source_rest[parent][:3,3])*scale
        else:position=source_rest[i][:3,3]*scale
        target.append(position)
    # Preserve original names while giving existing authoring parts explicit
    # matching bones. Runtime only consumes fixed positions/rotations JSON.
    bones=[]
    for i,b in enumerate(skeleton['bones']):
        parent=b['parent'];offset=target[i]-target[parent] if parent>=0 else target[i]
        bones.append(dict(name=b['name'],parent=parent,pos=offset.tolist()))
    action_names=['idle','idle_alert','walk','attack','attack_heavy','hit','death']
    # Keep native frame counts and root-lock flags. One scene end frame is only
    # a viewport bound, never an instruction to pad every exported action.
    keys=max(a['frames'] for a in skeleton['actions']);poses=[]
    # Blender runtime edit-bones point +Z (bone local +Y), so account for its
    # fixed rest basis rather than pretending BMD Euler axes are pose axes.
    q=np.array([[1.,0,0],[0,0,-1],[0,1,0]])
    for ai,action in enumerate(skeleton['actions']):
        sequence=[];frames=action['frames']
        for ki in range(frames):
            lo=hi=ki;t=0
            a=world(skeleton,ai,lo);b=world(skeleton,ai,hi)
            rotations=[];local_positions=[];target_rot=[]
            for i,bone in enumerate(skeleton['bones']):
                # Polar projection repairs numeric matrix interpolation into SO3.
                mix=(a[i][:3,:3]*(1-t)+b[i][:3,:3]*t)@source_rest[i][:3,:3].T
                u,_,vh=np.linalg.svd(mix);r=u@vh
                if np.linalg.det(r)<0:u[:,-1]*=-1;r=u@vh
                target_rot.append(r);parent=bone['parent'];local=r if parent<0 else target_rot[parent].T@r
                rotations.append(euler(q.T@local@q));offset=np.array(bones[i]['pos'])
                if parent<0:
                    delta=(a[i][:3,3]*(1-t)+b[i][:3,3]*t-source_rest[i][:3,3])*scale
                    if action['locked']:delta[:2]=0
                    offset=offset+q.T@delta
                local_positions.append(offset.tolist())
            sequence.append([local_positions,rotations])
        poses.append(sequence)
    native_actions=[dict(index=a['index'],frames=a['frames'],locked=a['locked']) for a in skeleton['actions']]
    return dict(bones=bones,actions=action_names,keys=keys,poses=poses,native_actions=native_actions,bone_aliases=ALIASES),dict(source=skeleton['path'],sha256=skeleton['sha256'],
        native_bone_order=source_names,original_actions=skeleton['actions'],resampled_keys=None,native_action_counts_preserved=True,
        transform='rest-relative world rotation delta, hierarchy local FK, authored target landmark offsets; root XY locked for native locked action',
        semantic_part_to_native=ALIASES,source_indices_preserved=True,source_files_modified=False,
        unverified=['foot-contact and armor collision require rendered action check','GameScene acceptance not performed'])
