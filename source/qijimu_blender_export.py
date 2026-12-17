"""Native BMD export from actual Blender meshes and evaluated pose matrices."""
import struct
import bpy
from blender_native_actions import export_header

def export_bmd(path,rig,objects,names,actions,keys):
    """MU v10: rigid bone weights, bone-local positions, flat normals, explicit UV."""
    action_pose_cache={}
    out=bytearray(b'BMD\x0a'+b'Yingzao Blender Golem'.ljust(32,b'\0')+struct.pack('<hhh',len(objects),len(names),len(actions)))
    order={n:i for i,n in enumerate(names)}
    rests=[rig.data.bones[n].matrix_local for n in names]
    exported=[]
    for mi,obj in enumerate(objects):
        mesh=obj.data;mesh.calc_loop_triangles();tris=[]
        for tri in mesh.loop_triangles:
            verts=[];normal=tri.normal.copy();uv=[];owner=None
            for li in tri.loops:
                vert=mesh.vertices[mesh.loops[li].vertex_index]
                weights=[g for g in vert.groups if g.weight>.999]
                if len(weights)!=1:raise ValueError('BMD requires one rigid bone per vertex')
                bone=order[obj.vertex_groups[weights[0].group].name]
                if owner is not None and owner!=bone:raise ValueError('Triangle spans rigid bones')
                owner=bone
                verts.append(rests[bone].inverted()@vert.co*100)
                uv.append(tuple(mesh.uv_layers.active.data[li].uv))
            n=rests[owner].to_3x3().inverted()@normal
            tris.append((owner,verts,n.normalized(),uv))
        count=len(tris)*3
        if count>32767:raise ValueError('BMD mesh vertex limit exceeded')
        out+=struct.pack('<hhhhh',count,count,count,len(tris),mi)
        for bone,p,n,uv in tris:
            for v in p:out+=struct.pack('<h2x3f',bone,*v)
        for ti,(bone,p,n,uv) in enumerate(tris):
            for vi in range(3):out+=struct.pack('<h2x3fh2x',bone,*n,ti*3+vi)
        for bone,p,n,uv in tris:
            for u,v in uv:out+=struct.pack('<2f',u,v)
        for ti in range(len(tris)):
            ids=(ti*3,ti*3+1,ti*3+2,0)
            out+=struct.pack('<Bx4h4h4h2x8fh2x',3,*ids,*ids,*ids,*([0.]*8),0)
        texture=obj.get('yingzao_texture_name','yz_golem_rock.tga' if mi==0 else 'yz_golem_core.tga')
        if texture not in ('yz_golem_rock.tga','yz_golem_core.tga'):raise ValueError('Unsupported explicit game texture')
        out+=texture.encode('ascii').ljust(32,b'\0')
        exported.append(tris)
    samples=[]
    for action in actions:
        rig.animation_data.action=action;rig.animation_data.action_slot=action.slots[0]
        poses=[]
        for frame in range(1,export_header(action,keys)['frames']+1):
            bpy.context.scene.frame_set(frame);bpy.context.view_layer.update()
            mats=[rig.pose.bones[n].matrix.copy() for n in names]
            local=[]
            for i,n in enumerate(names):
                parent=rig.data.bones[n].parent
                m=mats[order[parent.name]].inverted()@mats[i] if parent else mats[i]
                if any(abs(v-1)>1e-5 for v in m.to_scale()):raise ValueError('Unsupported scaled bone')
                local.append((m.to_translation()*100,m.to_euler('XYZ')))
            # Compare native rigid deformation and actual Blender evaluated mesh.
            deps=bpy.context.evaluated_depsgraph_get();error=0.
            for obj in objects:
                evaluated=obj.evaluated_get(deps);em=evaluated.to_mesh()
                try:
                    for vi in range(0,len(obj.data.vertices),19):
                        vert=obj.data.vertices[vi];group=next(g for g in vert.groups if g.weight>.999)
                        bi=order[obj.vertex_groups[group.group].name]
                        world=[]
                        for j,(p,r) in enumerate(local):
                            lm=r.to_matrix().to_4x4();lm.translation=p/100
                            parent=rig.data.bones[names[j]].parent
                            world.append(world[order[parent.name]]@lm if parent else lm)
                        expected=world[bi]@rests[bi].inverted()@vert.co
                        error=max(error,(expected-em.vertices[vi].co).length*100)
                finally:evaluated.to_mesh_clear()
            if error>.002:raise ValueError('Blender/BMD deformation mismatch: '+str(error))
            poses.append(local)
            samples.append(dict(action=action.name,frame=frame,max_error_game_units=error))
        action.use_fake_user=True
        action_pose_cache[action.name]=poses
    for action in actions:
        header=export_header(action,keys);out+=struct.pack('<h?',header['frames'],header['locked'])
        if header['locked']:
            # Store actual authored root samples, not the source character's
            # different proportions. Native lock semantics remain explicit.
            for pose in action_pose_cache[action.name]:out+=struct.pack('<3f',*pose[0][0])
    for i,n in enumerate(names):
        parent=rig.data.bones[n].parent
        out+=b'\0'+n.encode().ljust(32,b'\0')+struct.pack('<h',order[parent.name] if parent else -1)
        for action in actions:
            poses=action_pose_cache[action.name]
            for pose in poses:out+=struct.pack('<3f',*pose[i][0])
            for pose in poses:out+=struct.pack('<3f',*pose[i][1])
    path.write_bytes(out)
    return dict(samples=len(samples),max_error_game_units=max(s['max_error_game_units'] for s in samples),
                bones=len(names),actions=[a.name for a in actions],triangles=sum(len(t) for t in exported),
                native_action_headers=[dict(name=a.name,**export_header(a,keys)) for a in actions],
                source='Blender mesh UV rigid weights and evaluated pose matrices',engine_verified=False)


