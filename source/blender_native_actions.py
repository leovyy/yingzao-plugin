"""Native action headers are explicit; viewport ranges are not clip lengths."""
import hashlib
import json
import math


def native_actions(data):
    names=data['actions'];poses=data['poses']
    if len(names)!=len(poses):raise ValueError('Action/pose count mismatch')
    native=data.get('native_actions')
    if native is None:
        native=[dict(index=i,frames=len(rows),locked=False) for i,rows in enumerate(poses)]
    if len(native)!=len(names):raise ValueError('Native action metadata count mismatch')
    for i,(row,frames) in enumerate(zip(native,poses)):
        if set(row)!={'index','frames','locked'} or row['index']!=i or type(row['frames']) is not int or not 1<=row['frames']<=120:
            raise ValueError('Invalid native action identity/frame count')
        if type(row['locked']) is not bool or len(frames)!=row['frames']:
            raise ValueError('Native action samples differ from header')
    return native


def export_header(action,default_keys):
    raw=action.get('yingzao_native_action')
    row=json.loads(raw) if raw else dict(frames=default_keys,locked=False)
    if type(row.get('frames')) is not int or row['frames']<1 or type(row.get('locked')) is not bool:
        raise ValueError('Invalid stored native action metadata')
    return row


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()


def validate_update(data,bone_names,headers):
    """Validate all fixed native key data before any Blender state is changed."""
    if not isinstance(data,dict) or set(data)!={'rig_sha256','before_sha256','updates'}:
        raise ValueError('Invalid native action update fields')
    for key in ('rig_sha256','before_sha256'):
        value=data[key]
        if not isinstance(value,str) or len(value)!=64 or any(c not in '0123456789abcdef' for c in value):raise ValueError('Invalid action fingerprint')
    if not 1<=len(bone_names)<=64 or not isinstance(data['updates'],list) or not 1<=len(data['updates'])<=20:
        raise ValueError('Action update budget exceeded')
    seen=set()
    for update in data['updates']:
        if not isinstance(update,dict) or set(update)!={'name','header','poses'}:raise ValueError('Invalid action update')
        name=update['name']
        if name not in headers or name in seen:raise ValueError('Unknown or repeated existing action')
        seen.add(name)
        header=update['header']
        if not isinstance(header,dict) or set(header)!={'index','frames','locked'} or type(header['index']) is not int or type(header['frames']) is not int or not 1<=header['frames']<=120 or type(header['locked']) is not bool:
            raise ValueError('Invalid native action header')
        if update['header']!=headers[name]:raise ValueError('Native action identity/frame count/root lock cannot change')
        poses=update['poses']
        if not isinstance(poses,list) or len(poses)!=headers[name]['frames']:raise ValueError('Native action samples differ from header')
        for frame in poses:
            if not isinstance(frame,list) or len(frame)!=len(bone_names):raise ValueError('Action bone count mismatch')
            for sample in frame:
                if not isinstance(sample,list) or len(sample)!=2:raise ValueError('Expected local location/euler only')
                for i,vector in enumerate(sample):
                    if not isinstance(vector,list) or len(vector)!=3 or any(type(v) not in (int,float) or not math.isfinite(v) or abs(v)>(20 if i==0 else math.tau*4) for v in vector):raise ValueError('Nonfinite or out of bounds pose')
    return data


def rig_fingerprint(rig):
    return digest([dict(name=b.name,parent=b.parent.name if b.parent else None,matrix=[[float(x) for x in row] for row in b.matrix_local]) for b in rig.data.bones])


def sample_actions(rig,actions,scene):
    """Sample local transforms, preserving active action/frame after inspection."""
    import bpy
    old=rig.animation_data.action;slot=rig.animation_data.action_slot;frame=scene.frame_current;result=[]
    try:
        for action in actions:
            header=export_header(action,scene.frame_end);rig.animation_data.action=action;rig.animation_data.action_slot=action.slots[0];poses=[]
            for key in range(1,header['frames']+1):
                scene.frame_set(key);bpy.context.view_layer.update()
                poses.append([[list(p.location),list(p.rotation_euler)] for p in rig.pose.bones])
            result.append(dict(name=action.name,header=header,poses=poses))
    finally:
        rig.animation_data.action=old
        if old:rig.animation_data.action_slot=slot
        scene.frame_set(frame);bpy.context.view_layer.update()
    return result


def apply_update(rig,actions,scene,data,identity,backup):
    """Apply only validated numeric keys; old clips and preapply blend survive."""
    import bpy
    headers={a.name:export_header(a,scene.frame_end) for a in actions};names=[b.name for b in rig.data.bones]
    validate_update(data,names,headers)
    if rig_fingerprint(rig)!=data['rig_sha256']:raise ValueError('Native rig changed since action planning')
    if digest(sample_actions(rig,actions,scene))!=data['before_sha256']:raise ValueError('Existing actions changed since action planning')
    if backup.exists():raise ValueError('Preapply checkpoint already exists')
    backup.parent.mkdir(parents=True,exist_ok=True);bpy.ops.wm.save_as_mainfile(filepath=str(backup),copy=True)
    if not backup.is_file():raise ValueError('Preapply checkpoint was not saved')
    old_active=rig.animation_data.action.name if rig.animation_data.action else None
    for update in data['updates']:
        index=next(i for i,a in enumerate(actions) if a.name==update['name']);old=actions[index]
        old.name=update['name']+'__before_'+identity;old.use_fake_user=True
        action=bpy.data.actions.new(update['name']);action['yingzao_owned']=True;action['yingzao_native_action']=json.dumps(update['header']);action['yingzao_action_update']=identity
        rig.animation_data.action=action
        for key,frame in enumerate(update['poses'],1):
            for bone,sample in zip(rig.pose.bones,frame):
                bone.rotation_mode='XYZ';bone.location=sample[0];bone.rotation_euler=sample[1]
                bone.keyframe_insert('location',frame=key,group=bone.name);bone.keyframe_insert('rotation_euler',frame=key,group=bone.name)
        action.use_fake_user=True;actions[index]=action
    rig['yingzao_actions']=json.dumps([a.name for a in actions]);rig.animation_data.action=next((a for a in actions if a.name==old_active),actions[0]);rig.animation_data.action_slot=rig.animation_data.action.slots[0];scene.frame_set(1)
    return dict(preapply_checkpoint=str(backup),preapply_sha256=hashlib.sha256(backup.read_bytes()).hexdigest(),updated=[u['name'] for u in data['updates']],after_sha256=digest(sample_actions(rig,actions,scene)))
