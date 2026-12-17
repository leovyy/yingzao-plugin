"""Fixed local authoring/export script, executed only by Blender.

Input is bounded mesh/rig data produced by qijimu_blender, never executable text.
The BMD is exported from the real Blender mesh, UVs, bone weights and actions.
"""
import json
import math
from pathlib import Path
import struct
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))

import bpy
from mathutils import Matrix, Vector


def material(name, path, emission=False):
    mat=bpy.data.materials.new(name);mat.use_nodes=True
    nodes=mat.node_tree.nodes;shader=nodes.get('Principled BSDF')
    tex=nodes.new('ShaderNodeTexImage');tex.image=bpy.data.images.load(str(path));tex.image.pack()
    mat.node_tree.links.new(tex.outputs['Color'],shader.inputs['Base Color'])
    shader.inputs['Roughness'].default_value=.82
    if emission:
        mat.node_tree.links.new(tex.outputs['Color'],shader.inputs['Emission Color'])
        shader.inputs['Emission Strength'].default_value=1.4
    return mat


from qijimu_blender_export import export_bmd


def aim(obj,point):
    obj.rotation_euler=(Vector(point)-obj.location).to_track_quat('-Z','Y').to_euler()


action_pose_cache={}
job=Path(sys.argv[sys.argv.index('--')+1]);data=json.loads(job.read_text(encoding='utf-8'))
folder=job.parent
if '--live' in sys.argv:
    bpy.context.preferences.view.show_splash=False
    # Keep the startup window/workspace intact until the UI event loop is ready.
    for obj in list(bpy.data.objects):bpy.data.objects.remove(obj,do_unlink=True)
else:bpy.ops.wm.read_factory_settings(use_empty=True)
def author_steps():
    scene=bpy.context.scene;scene.name='Molten Ridge - authoring and animation';scene.render.fps=24
    scene.unit_settings.system='METRIC'
    arm=bpy.data.armatures.new('Golem_Skeleton');rig=bpy.data.objects.new('Golem_Rig',arm);scene.collection.objects.link(rig)
    bpy.context.view_layer.objects.active=rig;rig.select_set(True);bpy.ops.object.mode_set(mode='EDIT')
    heads=[];names=[b['name'] for b in data['bones']]
    for b in data['bones']:
        head=Vector(b['pos'])/100
        if b['parent']>=0:head+=heads[b['parent']]
        heads.append(head)
        bone=arm.edit_bones.new(b['name']);bone.head=head;bone.tail=head+Vector((0,.18,0))
        if b['parent']>=0:bone.parent=arm.edit_bones[names[b['parent']]]
        yield '建立骨骼 · '+b['name']
    bpy.ops.object.mode_set(mode='OBJECT');rig.show_in_front=True;arm.display_type='STICK'
    mats=[material('Basalt armor - game diffuse',folder/'rock.png'),material('Molten core - emissive preview',folder/'core.png',True)]
    objects=[]
    for mi,tris in enumerate(data['meshes']):
        vertices=[];faces=[];uvs=[];owners=[]
        mesh=bpy.data.meshes.new('Armor_Mesh' if mi==0 else 'Core_Mesh')
        obj=bpy.data.objects.new(mesh.name,mesh);scene.collection.objects.link(obj);objects.append(obj)
        last_bone=None
        for bone,points,normal,uv in sorted(tris,key=lambda t:t[0]):
            if bone!=last_bone and vertices:
                mesh.clear_geometry();mesh.from_pydata(vertices,[],faces);mesh.update()
                yield '建立'+('岩甲网格' if mi==0 else '熔核网格')+' · '+names[last_bone]
            last_bone=bone
            base=len(vertices);vertices.extend([tuple(Vector(p)/100+heads[bone]) for p in points])
            faces.append((base,base+1,base+2));uvs.extend(uv);owners.extend([bone]*3)
        mesh.clear_geometry();mesh.from_pydata(vertices,[],faces);mesh.update()
        mesh.materials.append(mats[mi]);layer=mesh.uv_layers.new(name='GameUV')
        for li,uv in enumerate(uvs):layer.data[li].uv=uv
        for bi,n in enumerate(names):
            indices=[i for i,owner in enumerate(owners) if owner==bi]
            group=obj.vertex_groups.new(name=n)
            if indices:group.add(indices,1.,'REPLACE')
        modifier=obj.modifiers.new('Rigid armor follows skeleton','ARMATURE');modifier.object=rig;obj.parent=rig
        yield '绑定UV、材质与骨骼 · '+obj.name
    rig.animation_data_create();actions=[]
    for ai,name in enumerate(data['actions']):
        action=bpy.data.actions.new(name);rig.animation_data.action=action;actions.append(action)
        for ki,(positions,rotations) in enumerate(data['poses'][ai]):
            for bi,n in enumerate(names):
                p=rig.pose.bones[n];p.rotation_mode='XYZ'
                p.location=(Vector(positions[bi])-Vector(data['bones'][bi]['pos']))/100;p.rotation_euler=rotations[bi]
                p.keyframe_insert('location',frame=ki+1,group=n);p.keyframe_insert('rotation_euler',frame=ki+1,group=n)
        action.use_fake_user=True
        scene.frame_set(7)
        yield '写入关键帧 · '+name
    proof=export_bmd(folder/'MoltenRidge.bmd',rig,objects,names,actions,data['keys'])
    (folder/'blender-validation.json').write_text(json.dumps(proof,indent=2),encoding='utf-8')
    yield '导出BMD并核对骨骼变形采样'
    for a in actions:
        track=rig.animation_data.nla_tracks.new();track.name=a.name
        strip=track.strips.new(a.name,1,a);track.mute=True
    rig.animation_data.action=actions[2];rig.animation_data.action_slot=actions[2].slots[0]
    scene.frame_start=1;scene.frame_end=data['keys'];scene.frame_set(7)
    cam_data=bpy.data.cameras.new('Presentation_Camera');cam=bpy.data.objects.new('Presentation_Camera',cam_data);scene.collection.objects.link(cam)
    cam.location=(5,-9,4.8);aim(cam,(0,0,1.9));cam_data.type='ORTHO';cam_data.ortho_scale=4.9;scene.camera=cam
    for name,loc,energy,size in [('Key',(-3,-5,7),1200,5),('Rim',(4,2,5),1500,4),('Fill',(2,-3,2),240,4)]:
        lamp=bpy.data.lights.new(name,'AREA');lamp.energy=energy;lamp.shape='DISK';lamp.size=size
        obj=bpy.data.objects.new(name,lamp);scene.collection.objects.link(obj);obj.location=loc;aim(obj,(0,0,2))
    scene.world=bpy.data.worlds.new('Charcoal studio');scene.world.use_nodes=True
    scene.world.node_tree.nodes['Background'].inputs[0].default_value=(.035,.045,.065,1)
    scene.render.engine='BLENDER_EEVEE';scene.render.resolution_x=768;scene.render.resolution_y=768;scene.render.resolution_percentage=100
    scene.render.image_settings.file_format='PNG';scene.render.filepath=str(folder/'blender-preview.png')
    scene.view_settings.view_transform='AgX'
    ref_collection=bpy.data.collections.new('01 Reference - approved design');scene.collection.children.link(ref_collection)
    ref=bpy.data.objects.new('Approved front side back - reference only',None);ref.empty_display_type='IMAGE';ref.data=bpy.data.images.load(data['reference']);ref.data.pack()
    ref.empty_display_size=7;ref.location=(0,2,2.1);ref.rotation_euler=(math.pi/2,0,0);ref.hide_render=True;ref_collection.objects.link(ref);ref.hide_set(True)
    for obj in scene.objects:obj.select_set(False)
    rig.select_set(True);bpy.context.view_layer.objects.active=rig
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type=='VIEW_3D':
                area.spaces.active.region_3d.view_location=(0,0,1.9);area.spaces.active.region_3d.view_distance=6
                area.spaces.active.region_3d.view_rotation=cam.rotation_euler.to_quaternion()
                area.spaces.active.shading.type='MATERIAL';area.spaces.active.shading.color_type='MATERIAL'
    bpy.data.texts.new('START HERE - beginner guide').write('''映造 · 熔脊魔像制作工程\n\n这是可编辑的基础模型，不是设计图的自动高保真重建。\nArmor_Mesh：岩甲网格。Tab 进入编辑模式查看三角形；Tab 返回物体模式。\nCore_Mesh：胸核与眼部。它使用单独贴图。\nGolem_Rig：15 根骨骼。选它后切到姿态模式，可看身体怎样跟随骨骼运动。\n空格播放/暂停；下方时间线 1-25 帧，当前选择 walk 行走。\n在动画工作区的动作编辑器选择 idle / walk / attack / death 可检查不同动作。\nUV 编辑工作区显示 GameUV：它是模型表面与二维贴图之间的坐标对应。\n当前使用逐面法线，没有法线贴图，也没有高模烘焙。\n01 Reference 集合保存了已确认三视图，仅作参考，默认隐藏、不参与渲染。\n游戏使用同工程导出的 MoltenRidge.bmd 与两张 OZT 贴图。\nBlender 动作与导出 BMD 的采样对应已验证；这不等于游戏内已验收。\n''')
    from qijimu_blender_ui import focus
    focus()
    bpy.ops.wm.save_as_mainfile(filepath=str(folder/'MoltenRidge.blend'))
    yield '已保存可编辑Blender工程'
    for obj in scene.objects:obj.select_set(obj in objects or obj==rig)
    bpy.ops.export_scene.gltf(filepath=str(folder/'MoltenRidge.glb'),export_format='GLB',use_selection=True,export_animations=True,export_animation_mode='ACTIONS')
    bpy.ops.render.render(write_still=True)
    yield '已渲染材质预览 · 准备动作序列'
    for ai in (0,2,3,6):
        rig.animation_data.action=actions[ai];rig.animation_data.action_slot=actions[ai].slots[0]
        d=folder/('frames-'+data['actions'][ai]);d.mkdir(exist_ok=True)
        scene.render.resolution_x=384;scene.render.resolution_y=384
        for ki in range(1,data['keys']+1,2):
            scene.frame_set(ki);scene.render.filepath=str(d/f'{ki:03}.png');bpy.ops.render.render(write_still=True)
            yield '渲染动作 · '+data['actions'][ai]+' / 帧 '+str(ki)
    rig.animation_data.action=actions[2];rig.animation_data.action_slot=actions[2].slots[0];scene.frame_set(1)
    print('YINGZAO_BLENDER_COMPLETE '+str(folder))

if '--live' in sys.argv:
    from qijimu_blender_ui import start
    start(author_steps(),folder)
else:
    for message in author_steps():print('YINGZAO_STAGE '+message,flush=True)
