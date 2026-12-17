"""Blender-only model reference renderer. Auto-execution is disabled by caller."""
import json,sys,math
from pathlib import Path
import bpy
from mathutils import Vector
job=json.loads(Path(sys.argv[sys.argv.index('--')+1]).read_text(encoding='utf-8'));source=Path(job['source']);output=Path(job['output'])
suffix=source.suffix.lower()
if suffix=='.blend':bpy.ops.wm.open_mainfile(filepath=str(source),load_ui=False,use_scripts=False)
else:
    bpy.ops.object.select_all(action='SELECT');bpy.ops.object.delete(use_global=False)
    if suffix in ('.glb','.gltf'):bpy.ops.import_scene.gltf(filepath=str(source))
    elif suffix=='.fbx':bpy.ops.import_scene.fbx(filepath=str(source))
    else:bpy.ops.wm.obj_import(filepath=str(source))
meshes=[o for o in bpy.context.scene.objects if o.type=='MESH']
if not meshes:raise ValueError('模型没有可预览的网格')
if len(meshes)>500 or sum(len(o.data.vertices) for o in meshes)>2000000:raise ValueError('模型过大，请先提供精简参考版本')
bpy.context.view_layer.update();points=[o.matrix_world@Vector(c) for o in meshes for c in o.bound_box]
lo=Vector(tuple(min(p[i] for p in points) for i in range(3)));hi=Vector(tuple(max(p[i] for p in points) for i in range(3)));center=(lo+hi)/2;extent=max(*(hi-lo),.01)
scene=bpy.context.scene;scene.render.engine='BLENDER_WORKBENCH';scene.display.shading.light='STUDIO';scene.display.shading.color_type='TEXTURE';scene.render.film_transparent=True
scene.render.resolution_x=768;scene.render.resolution_y=768;scene.render.resolution_percentage=100;scene.render.image_settings.file_format='PNG'
for label,direction in (('正面',(0,-3,0)),('侧面',(3,0,0)),('背面',(0,3,0))):
    bpy.ops.object.camera_add(location=center+Vector(direction)*extent);camera=bpy.context.object
    camera.rotation_euler=(center-camera.location).to_track_quat('-Z','Y').to_euler();camera.data.type='ORTHO';camera.data.ortho_scale=extent*1.2;scene.camera=camera
    scene.render.filepath=str(output/(label+'.png'));bpy.ops.render.render(write_still=True)
(output/'result.json').write_text(json.dumps({'meshes':len(meshes),'vertices':sum(len(o.data.vertices) for o in meshes),'dimensions':list(hi-lo)},ensure_ascii=False),encoding='utf-8')
