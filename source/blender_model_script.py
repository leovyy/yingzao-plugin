"""Fixed JSON authoring, with a real Blender event-loop tick per operation."""
import json,math,sys
from pathlib import Path
import bpy
from mathutils import Vector

sys.path.insert(0,str(Path(__file__).resolve().parent))
job=json.loads(Path(sys.argv[sys.argv.index('--')+1]).read_text(encoding='utf-8'))
output=Path(job['output'])
if '--live' in sys.argv:
    # Session-only; never save global user preferences.
    bpy.context.preferences.view.show_splash=False

def author_steps():
    bpy.ops.object.select_all(action='SELECT');bpy.ops.object.delete(use_global=False)
    yield '建立独立制作场景；用户原窗口未修改'
    for row in job['scene']['objects']:
        kind=row['type']
        if kind=='mesh':
            mesh=bpy.data.meshes.new(row['name']);mesh.from_pydata(row['vertices'],[],row['faces']);mesh.update()
            obj=bpy.data.objects.new(row['name'],mesh);bpy.context.collection.objects.link(obj)
        else:
            if kind=='cube':bpy.ops.mesh.primitive_cube_add(size=1)
            elif kind=='sphere':bpy.ops.mesh.primitive_uv_sphere_add(segments=24,ring_count=16,radius=.5)
            elif kind=='cylinder':bpy.ops.mesh.primitive_cylinder_add(vertices=24,radius=.5,depth=1)
            elif kind=='cone':bpy.ops.mesh.primitive_cone_add(vertices=24,radius1=.5,radius2=0,depth=1)
            else:bpy.ops.mesh.primitive_torus_add(major_segments=32,minor_segments=12,major_radius=.4,minor_radius=.1)
            obj=bpy.context.object
        obj.name=row['name'];obj.location=row['location'];obj.rotation_euler=[math.radians(v) for v in row['rotation']];obj.scale=row['scale']
        bpy.context.view_layer.update()
        yield '网格建立 · '+row['name']+'；几何决定轮廓'
        material=bpy.data.materials.new(row['name']+'材质');material.diffuse_color=row['color'];material.use_nodes=True
        shader=material.node_tree.nodes.get('Principled BSDF')
        shader.inputs['Base Color'].default_value=row['color'];shader.inputs['Metallic'].default_value=row['metallic'];shader.inputs['Roughness'].default_value=row['roughness'];obj.data.materials.append(material)
        obj.color=row['color']
        yield '材质应用 · '+row['name']+'；颜色、金属度与粗糙度'
    points=[obj.matrix_world@Vector(corner) for obj in bpy.context.scene.objects if obj.type=='MESH' for corner in obj.bound_box]
    lo=Vector(tuple(min(p[i] for p in points) for i in range(3)));hi=Vector(tuple(max(p[i] for p in points) for i in range(3)));center=(lo+hi)/2;extent=max(*(hi-lo),.01)
    bpy.ops.object.camera_add(location=center+Vector((1.6,-2.2,1.4))*extent)
    camera=bpy.context.object;camera.rotation_euler=(center-camera.location).to_track_quat('-Z','Y').to_euler();camera.data.type='ORTHO';camera.data.ortho_scale=extent*1.8;bpy.context.scene.camera=camera
    scene=bpy.context.scene;scene.render.engine='BLENDER_WORKBENCH';scene.display.shading.light='STUDIO';scene.display.shading.color_type='MATERIAL'
    scene.render.resolution_x=768;scene.render.resolution_y=768;scene.render.resolution_percentage=100;scene.render.image_settings.file_format='PNG';scene.render.film_transparent=True
    scene['yingzao_delivery']='静态模型初稿；未自动制作骨骼绑定、UV烘焙、动画或LOD。'
    scene['yingzao_notes']='\n'.join(job['scene']['notes']);scene.render.filepath=str(output/'preview.png')
    yield '构图与预览相机已建立；不改变网格尺寸'
    bpy.ops.wm.save_as_mainfile(filepath=str(output/'model.blend'))
    yield '已保存可编辑 Blender 工程'
    bpy.ops.export_scene.gltf(filepath=str(output/'model.glb'),export_format='GLB')
    yield '已导出 GLB 静态网格与材质'
    bpy.ops.render.render(write_still=True)
    yield '实际预览渲染已保存'

if '--live' in sys.argv:
    from qijimu_blender_ui import start
    start(author_steps(),output,filename='model.blend',autoplay=None)
else:
    from qijimu_blender_ui import stage
    for message in author_steps():stage(output,message)
    stage(output,'本机制作与导出完成',True)
