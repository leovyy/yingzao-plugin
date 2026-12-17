"""Persistent Blender timer consuming fixed, local JSON authoring commands.

Only the dedicated scene is edited. Other scenes/unsaved user objects are never
removed, and queued commands never contain Python or Blender operator names.
"""
import hashlib
import json
from pathlib import Path
import sys
import time

import bpy
from mathutils import Euler,Vector

sys.path.insert(0,str(Path(__file__).resolve().parent))
from blender_command_queue import pending,receipt,bounded_path
from blender_recovery import recovery_file
from blender_native_actions import native_actions


def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def start(root):
    root=Path(root).resolve();root.mkdir(parents=True,exist_ok=True)
    bpy.context.preferences.view.show_splash=False
    recovery=recovery_file(root)
    if recovery:
        if Path(bpy.data.filepath).resolve()!=Path(recovery['blend']).resolve():raise ValueError('Recovery file not loaded')
        scene=bpy.data.scenes.get(recovery['scene'])
        if scene is None:raise ValueError('Recovery scene missing; no empty replacement created')
        scene['yingzao_recovery_status']=recovery['review_status']
    else:scene=bpy.data.scenes.new('映造 · '+root.parent.parent.name+' · 持续制作')
    scene['yingzao_session_root']=str(root);scene['yingzao_stage']='真实制作会话已连接'
    for window in bpy.context.window_manager.windows:window.scene=scene
    scene.render.engine='BLENDER_EEVEE';scene.render.fps=24
    if scene.world is None:scene.world=bpy.data.worlds.new('映造工作室')
    scene.world.use_nodes=True
    nodes=scene.world.node_tree.nodes
    background=next((n for n in nodes if n.type=='BACKGROUND'),None) or nodes.new('ShaderNodeBackground')
    output=next((n for n in nodes if n.type=='OUTPUT_WORLD'),None) or nodes.new('ShaderNodeOutputWorld')
    if not output.inputs['Surface'].is_linked:scene.world.node_tree.links.new(background.outputs['Background'],output.inputs['Surface'])
    if not recovery:background.inputs[0].default_value=(.035,.045,.06,1)
    scene.unit_settings.system='METRIC';scene.view_settings.view_transform='Standard'
    scene.render.image_settings.file_format='PNG';scene.render.resolution_percentage=100
    active=[None];iterator=[None];focus_next=[True];verified_commands={}
    materials={m.name:m for obj in scene.objects if obj.type=='MESH' for m in obj.data.materials if m}
    existing_rig=scene.objects.get('YZ_Rig')
    bones=[b.name for b in existing_rig.data.bones] if existing_rig else []
    aliases=json.loads(existing_rig.get('yingzao_bone_aliases','{}')) if existing_rig else {}
    action_names=json.loads(existing_rig.get('yingzao_actions','[]')) if existing_rig else []
    actions=[bpy.data.actions[name] for name in action_names if name in bpy.data.actions]

    def progress(message,command=None,status='executing'):
        scene['yingzao_stage']=message;scene['yingzao_done']=False
        path=root/'live-state.json'
        value=json.loads(path.read_text(encoding='utf-8')) if path.exists() else {'events':[]}
        item=dict(at=time.time(),message=message,objects=len(scene.objects),
            mesh_vertices=sum(len(o.data.vertices) for o in scene.objects if o.type=='MESH'),
            command_id=command['id'] if command else None,source='Blender actual scene operation')
        item['status']=status
        value['events'].append(item);value.update(stage=message,at=item['at'],done=False,status=status)
        temp=path.with_suffix('.tmp');temp.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8');temp.replace(path)
        for window in bpy.context.window_manager.windows:
            for area in window.screen.areas:area.tag_redraw()

    def focus():
        for window in bpy.context.window_manager.windows:
            for area in window.screen.areas:
                if area.type=='VIEW_3D':
                    space=area.spaces.active;space.shading.type='MATERIAL';space.overlay.show_floor=False
                    space.overlay.show_axis_x=False;space.overlay.show_axis_y=False;space.show_region_ui=True
                    space.region_3d.view_location=(0,0,1.8);space.region_3d.view_distance=6.5
                    space.region_3d.view_rotation=Euler((1.5708,0,0),'XYZ').to_quaternion()
                    space.region_3d.view_perspective='ORTHO';area.tag_redraw()

    def camera(view):
        obj=scene.objects.get('YZ_Camera')
        if obj is None:
            obj=bpy.data.objects.new('YZ_Camera',bpy.data.cameras.new('YZ_Camera'));scene.collection.objects.link(obj)
        location={'front':(0,-9,1.85),'back':(0,9,1.85),'side':(9,0,1.85),'threequarter':(5,-9,4.2)}[view]
        obj.location=location;obj.rotation_euler=(Vector((0,0,1.85))-obj.location).to_track_quat('-Z','Y').to_euler()
        obj.data.type='ORTHO';obj.data.ortho_scale=4.1;scene.camera=obj
        if not scene.objects.get('YZ_Key'):
            for name,loc,energy in [('YZ_Key',(-4,-6,6),450),('YZ_Fill',(4,-3,4),250),('YZ_Rim',(0,5,6),550)]:
                light=bpy.data.lights.new(name,'AREA');light.energy=energy;light.shape='DISK';light.size=5
                lamp=bpy.data.objects.new(name,light);scene.collection.objects.link(lamp);lamp.location=loc
                lamp.rotation_euler=(Vector((0,0,1.8))-lamp.location).to_track_quat('-Z','Y').to_euler();lamp.hide_set(True)
        obj.hide_set(True)

    texture_outputs={}
    def steps(command):
        kind=command['kind'];data=command['data']
        if kind in ('texture_capture','texture_project','texture_bake'):
            from blender_texture_worker import execute
            texture_outputs[command['id']]=execute(root,scene,kind,data)
            yield '真实模型贴图工序完成 · '+kind
        elif kind=='import_model':
            if set(data)!={'file','sha256'}:raise ValueError('Import requires the owned file and SHA')
            source=bounded_path(root,data['file'])
            if source.suffix.lower()!='.glb' or sha(source)!=data['sha256']:raise ValueError('Owned GLB input mismatch')
            before=set(scene.objects)
            bpy.ops.import_scene.gltf(filepath=str(source))
            imported=[o for o in scene.objects if o not in before]
            if not any(o.type=='MESH' and len(o.data.vertices)>0 for o in imported):raise ValueError('No real mesh imported')
            for obj in imported:obj['yingzao_source_sha256']=data['sha256']
            yield '已导入真实网格、材质和UV · '+str(len(imported))+'个对象'
        elif kind=='material':
            if set(data)!={'name','texture','sha256','emission'}:raise ValueError('Invalid material data')
            path=bounded_path(root,data['texture'])
            if sha(path)!=data['sha256']:raise ValueError('Reference atlas fingerprint mismatch')
            image=bpy.data.images.load(str(path),check_existing=False);image.pack()
            mat=materials.get(data['name']) or bpy.data.materials.new(data['name']);mat.use_nodes=True
            nodes=mat.node_tree.nodes;nodes.clear();shader=nodes.new('ShaderNodeBsdfPrincipled');out=nodes.new('ShaderNodeOutputMaterial')
            tex=nodes.new('ShaderNodeTexImage');tex.image=image;tex.interpolation='Linear'
            mat.node_tree.links.new(tex.outputs['Color'],shader.inputs['Base Color']);shader.inputs['Roughness'].default_value=.88
            if data['emission']:
                mat.node_tree.links.new(tex.outputs['Color'],shader.inputs['Emission Color']);shader.inputs['Emission Strength'].default_value=.45
            mat.node_tree.links.new(shader.outputs['BSDF'],out.inputs['Surface']);materials[data['name']]=mat
            yield '材质已实际载入参考像素 · '+data['name']
        elif kind=='mesh':
            if set(data)!={'name','vertices','faces','uvs','material','bone'}:raise ValueError('Invalid mesh data')
            if len(data['vertices'])>16000 or len(data['faces'])>16000:raise ValueError('Mesh budget exceeded')
            if not data['name'].startswith('YZ_'):raise ValueError('Unowned mesh name')
            obj=scene.objects.get(data['name'])
            if obj is None:
                obj=bpy.data.objects.new(data['name'],bpy.data.meshes.new(data['name']));scene.collection.objects.link(obj)
            mesh=obj.data;mesh.clear_geometry();mesh.from_pydata(data['vertices'],[],data['faces']);mesh.update()
            if len(data['uvs'])!=sum(len(f) for f in data['faces']):raise ValueError('UV count mismatch')
            mesh.materials.clear();mesh.materials.append(materials[data['material']]);layer=mesh.uv_layers.get('GameUV') or mesh.uv_layers.new(name='GameUV')
            for index,uv in enumerate(data['uvs']):layer.data[index].uv=uv
            obj['yingzao_bone']=data['bone'];obj['reference_geometry']='manual contour interpretation; not automatic reconstruction'
            if bones:
                owner=aliases.get(data['bone'],data['bone'])
                if owner not in bones:raise ValueError('Unknown native bone: '+owner)
                obj['yingzao_bound_bone']=owner
                obj.vertex_groups.clear()
                rig=scene.objects.get('YZ_Rig');group=obj.vertex_groups.new(name=owner);group.add(list(range(len(mesh.vertices))),1.,'REPLACE')
                modifier=next((m for m in obj.modifiers if m.type=='ARMATURE'),None) or obj.modifiers.new('Game rigid articulation','ARMATURE');modifier.object=rig
            yield '已实际建立/更新网格 · '+data['name']
        elif kind=='rig':
            if not {'bones','actions','keys','poses'}<=set(data) or set(data)-{'bones','actions','keys','poses','native_actions','bone_aliases'}:raise ValueError('Invalid rig data')
            action_headers=native_actions(data)
            if len(data['bones'])>64 or len(data['actions'])>20 or data['keys']>120:raise ValueError('Rig budget exceeded')
            incoming_names={row['name'] for row in data['bones']};incoming_aliases=data.get('bone_aliases',{})
            if not isinstance(incoming_aliases,dict) or any(v not in incoming_names for v in incoming_aliases.values()):raise ValueError('Invalid native bone aliases')
            for obj in scene.objects:
                if obj.type=='MESH' and len(obj.data.vertices) and incoming_aliases.get(obj.get('yingzao_bone'),obj.get('yingzao_bone')) not in incoming_names:raise ValueError('Mesh has no declared skeleton mapping: '+obj.name)
            aliases.update(incoming_aliases)
            rig=scene.objects.get('YZ_Rig')
            if rig:raise ValueError('Rig exists; explicit new version required to replace skeleton')
            arm=bpy.data.armatures.new('YZ_Skeleton');rig=bpy.data.objects.new('YZ_Rig',arm);scene.collection.objects.link(rig)
            rig['yingzao_bone_aliases']=json.dumps(aliases)
            bpy.context.view_layer.objects.active=rig;rig.select_set(True);bpy.ops.object.mode_set(mode='EDIT');heads=[]
            for entry in data['bones']:
                bone=arm.edit_bones.new(entry['name']);parent=entry['parent'];head=Vector(entry['pos'])/100
                if parent>=0:head+=heads[parent];bone.parent=arm.edit_bones[data['bones'][parent]['name']]
                heads.append(head);bone.head=head;bone.tail=head+Vector((0,0,.12));bones.append(entry['name'])
            bpy.ops.object.mode_set(mode='OBJECT');yield '真实骨骼已建立 · '+str(len(bones))+'根'
            for obj in list(scene.objects):
                if obj.type!='MESH' or not obj.data.vertices:continue
                owner=aliases.get(obj.get('yingzao_bone'),obj.get('yingzao_bone'))
                if owner not in bones:raise ValueError('Mesh has no declared skeleton mapping: '+obj.name)
                obj['yingzao_bound_bone']=owner
                group=obj.vertex_groups.new(name=owner);group.add(list(range(len(obj.data.vertices))),1.,'REPLACE')
                modifier=obj.modifiers.new('Game rigid articulation','ARMATURE');modifier.object=rig
                yield '绑定真实顶点权重 · '+obj.name
            rig.animation_data_create()
            for ai,name in enumerate(data['actions']):
                action=bpy.data.actions.new(name);action['yingzao_owned']=True
                action['yingzao_native_action']=json.dumps(action_headers[ai]);rig.animation_data.action=action;actions.append(action)
                for ki,(positions,rotations) in enumerate(data['poses'][ai]):
                    for bi,n in enumerate(bones):
                        pose=rig.pose.bones[n];pose.rotation_mode='XYZ';pose.location=(Vector(positions[bi])-Vector(data['bones'][bi]['pos']))/100;pose.rotation_euler=rotations[bi]
                        pose.keyframe_insert('location',frame=ki+1,group=n);pose.keyframe_insert('rotation_euler',frame=ki+1,group=n)
                action.use_fake_user=True;yield '真实动作关键帧 · '+name
            rig['yingzao_actions']=json.dumps([a.name for a in actions])
            rig.animation_data.action=actions[0];rig.animation_data.action_slot=actions[0].slots[0];scene.frame_start=1;scene.frame_end=data['keys'];scene.frame_set(1)
        elif kind=='native_actions':
            from blender_native_actions import apply_update
            rig=scene.objects.get('YZ_Rig')
            if rig is None or not actions:raise ValueError('No existing owned native rig/actions')
            backup=bounded_path(root,'checkpoints/action-before-'+command['id']+'.blend')
            proof=apply_update(rig,actions,scene,data,command['id'],backup)
            folder=root/'action-updates';folder.mkdir(exist_ok=True)
            (folder/(command['id']+'.json')).write_text(json.dumps(proof,indent=2),encoding='utf-8')
            yield '真实原生动作已更新 · '+', '.join(proof['updated'])
        elif kind=='preview':
            if set(data)!={'view','file','width','height'}:raise ValueError('Invalid preview data')
            if data['view'] not in ('front','back','side','threequarter'):raise ValueError('Invalid view')
            if not (64<=data['width']<=2048 and 64<=data['height']<=2048):raise ValueError('Preview size exceeded')
            target=bounded_path(root,data['file']);target.parent.mkdir(parents=True,exist_ok=True);camera(data['view'])
            scene.render.resolution_x=data['width'];scene.render.resolution_y=data['height'];scene.render.filepath=str(target)
            bpy.ops.render.render(write_still=True);yield '实际渲染 · '+data['view']
        elif kind=='checkpoint':
            if set(data)!={'file'}:raise ValueError('Invalid checkpoint data')
            target=bounded_path(root,data['file']);target.parent.mkdir(parents=True,exist_ok=True)
            if target.suffix!='.blend':raise ValueError('Only blend checkpoints permitted')
            bpy.ops.wm.save_as_mainfile(filepath=str(target));yield '真实可编辑工程已保存 · '+target.name
        elif kind=='play_action':
            if set(data)!={'action'}:raise ValueError('Invalid action selection')
            rig=scene.objects.get('YZ_Rig');action=next((a for a in actions if a.name==data['action']),None)
            if rig is None or action is None:raise ValueError('Requested actual action does not exist')
            from blender_native_actions import export_header
            rig.animation_data.action=action;rig.animation_data.action_slot=action.slots[0]
            scene.frame_end=export_header(action,scene.frame_end)['frames'];scene.frame_set(1)
            if not bpy.context.screen.is_animation_playing:bpy.ops.screen.animation_play()
            yield '真实动作播放 · '+data['action']
        elif kind=='export_native':
            if set(data)!={'file','validation'}:raise ValueError('Invalid native export data')
            rig=scene.objects.get('YZ_Rig')
            if not rig or not actions:raise ValueError('No completed actual skeleton/actions')
            # Merge a temporary copy only, retaining editable named source parts.
            groups={}
            for obj in scene.objects:
                if obj.type!='MESH' or not obj.name.startswith('YZ_'):continue
                if not obj.data.vertices:continue
                if len(obj.data.materials)!=1:raise ValueError('Export requires explicit single-material parts')
                material=obj.data.materials[0].name
                group=groups.setdefault(material,dict(vertices=[],faces=[],uvs=[],owners=[]))
                vertices=group['vertices'];faces=group['faces'];uvs=group['uvs'];owners=group['owners']
                base=len(vertices);vertices.extend([tuple(obj.matrix_world@v.co) for v in obj.data.vertices])
                for polygon in obj.data.polygons:
                    faces.append([base+v for v in polygon.vertices])
                    uvs.extend(tuple(obj.data.uv_layers.active.data[li].uv) for li in polygon.loop_indices)
                owners.extend([obj.get('yingzao_bound_bone',obj['yingzao_bone'])]*len(obj.data.vertices))
            exports=[]
            try:
                for material,group in groups.items():
                    mesh=bpy.data.meshes.new('YZ_NativeExportMesh');mesh.from_pydata(group['vertices'],[],group['faces']);mesh.update()
                    layer=mesh.uv_layers.new(name='GameUV')
                    for i,value in enumerate(group['uvs']):layer.data[i].uv=value
                    obj=bpy.data.objects.new('YZ_NativeExport',mesh);scene.collection.objects.link(obj);exports.append(obj)
                    obj['yingzao_texture_name']='yz_golem_core.tga' if 'Core' in material else 'yz_golem_rock.tga'
                    for name in bones:
                        vertex_group=obj.vertex_groups.new(name=name);indices=[i for i,value in enumerate(group['owners']) if value==name]
                        if indices:vertex_group.add(indices,1.,'REPLACE')
                    modifier=obj.modifiers.new('Validated game skeleton','ARMATURE');modifier.object=rig
                from qijimu_blender_export import export_bmd
                target=bounded_path(root,data['file']);target.parent.mkdir(parents=True,exist_ok=True)
                proof=export_bmd(target,rig,exports,bones,actions,scene.frame_end)
                path=bounded_path(root,data['validation']);path.write_text(json.dumps(proof,indent=2),encoding='utf-8')
            finally:
                for obj in exports:
                    mesh=obj.data;bpy.data.objects.remove(obj,do_unlink=True);bpy.data.meshes.remove(mesh)
            scene.frame_set(1);yield '实际Blender网格/权重/动作导出BMD并核对采样'
        elif kind=='inspect':yield '真实场景检查 · '+str(len(scene.objects))+'个对象'
        else:raise ValueError('Current runtime does not implement this command; reload required')

    def tick():
        try:
            if bpy.context.window is None:return .2
            if (root/'blocked-command.json').exists():return .2
            if focus_next[0]:focus();focus_next[0]=False
            if active[0] is None:
                command=next(pending(root,verified=verified_commands),None)
                if command is None:
                    path=root/'live-state.json'
                    state=json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
                    if state.get('status')=='executing':progress('当前制作批次已完成 · 等待下一批真实操作',status='idle')
                    return .2
                active[0]=command;receipt(root,command,'running',started=time.time());iterator[0]=steps(command)
            command=active[0]
            try:progress(next(iterator[0]),command)
            except StopIteration:
                outputs={}
                if command['kind'] in ('preview','checkpoint','export_native'):
                    output=bounded_path(root,command['data']['file'])
                    if not output.is_file():raise ValueError('Command output missing at completion')
                    outputs=dict(output_file=command['data']['file'],output_sha256=sha(output),output_saved_at=output.stat().st_mtime)
                if command['id'] in texture_outputs:
                    proof=texture_outputs.pop(command['id']);outputs=dict(output_file=proof['file'],output_sha256=proof['sha256'])
                receipt(root,command,'completed',finished=time.time(),scene=scene.name,objects=len(scene.objects),
                    mesh_vertices=sum(len(o.data.vertices) for o in scene.objects if o.type=='MESH'),**outputs)
                active[0]=None;iterator[0]=None
            return .04
        except Exception as exc:
            if active[0]:
                failure=receipt(root,active[0],'failed',error=str(exc),finished=time.time())
                (root/'blocked-command.json').write_text(json.dumps(failure,ensure_ascii=False,indent=2),encoding='utf-8')
            else:
                (root/'blocked-command.json').write_text(json.dumps(dict(status='needs_reconciliation',error=str(exc),at=time.time()),ensure_ascii=False,indent=2),encoding='utf-8')
            progress('本步骤失败，未自动重发：'+str(exc)[:200],active[0],status='failed' if active[0] else 'needs_reconciliation');active[0]=None;iterator[0]=None
            return .2
    from qijimu_blender_ui import install
    install()
    blocked=root/'blocked-command.json'
    blocked_status=json.loads(blocked.read_text(encoding='utf-8')).get('status','failed') if blocked.exists() else 'idle'
    progress('先前步骤异常 · 后续命令未继续，等待核对' if blocked.exists() else '恢复场景已连接 · 待审恢复起点' if recovery else '持久在线会话已建立；等待真实网格更新',status=blocked_status)
    bpy.app.timers.register(tick,first_interval=.5,persistent=True)
    (root/'runtime-ready.json').write_text(json.dumps(dict(pid=__import__('os').getpid(),scene=scene.name,protocol=1,implementation_sha256=sha(Path(__file__)),at=time.time())),encoding='utf-8')
    return dict(tick=tick,scene=scene)


if __name__=='__main__':start(Path(sys.argv[sys.argv.index('--')+1]))
