"""Fixed Blender process entry: import generated GLB or simulate object particles."""
import hashlib
import json
import math
from pathlib import Path
import sys
import time


def main(job_path):
    import bpy
    from mathutils import Vector
    started=time.monotonic()
    job=json.loads(Path(job_path).read_text(encoding="utf-8"))
    workspace=Path(job["workspace"]).resolve(strict=True)
    destination=Path(job["destination"]).resolve()
    if not destination.is_relative_to(workspace):raise ValueError("Blender输出越过授权项目。")
    destination.mkdir(parents=True,exist_ok=True)
    source=Path(job["source"]).resolve(strict=True)
    if not source.is_relative_to(workspace) or hashlib.sha256(source.read_bytes()).hexdigest()!=job["source_sha256"]:
        raise ValueError("Blender输入不在当前项目或指纹已变。")
    bpy.ops.object.select_all(action="SELECT");bpy.ops.object.delete(use_global=False)
    scene=bpy.context.scene
    scene.render.engine="BLENDER_EEVEE_NEXT" if bpy.app.version<(5,0,0) else "BLENDER_EEVEE"
    scene.render.resolution_percentage=100
    scene.render.film_transparent=True
    scene.render.image_settings.file_format="PNG";scene.render.image_settings.color_mode="RGBA"
    scene.render.image_settings.color_depth="8"
    scene.view_settings.view_transform="Standard"
    scene.render.resolution_x,scene.render.resolution_y=job["canvas"]
    world=bpy.data.worlds.new("XiaoyingWorld");world.use_nodes=True
    world.node_tree.nodes["Background"].inputs["Color"].default_value=(.12,.12,.12,1)
    world.node_tree.nodes["Background"].inputs["Strength"].default_value=.4
    scene.world=world
    if job["mode"]=="import_model":
        bpy.ops.import_scene.gltf(filepath=str(source))
        objects=[o for o in scene.objects if o.type=="MESH"]
        if not objects:raise ValueError("生成GLB没有可导入网格。")
        points=[o.matrix_world@Vector(p) for o in objects for p in o.bound_box]
        low=Vector(tuple(min(p[i] for p in points) for i in range(3)))
        high=Vector(tuple(max(p[i] for p in points) for i in range(3)))
        center=(low+high)/2;radius=max(high-low)/2
        radius=max(radius,.1)
        bpy.ops.object.camera_add(location=center+Vector((2.3,-3.5,2.1))*radius)
        camera=bpy.context.object;camera.name="映造预览相机"
        camera.rotation_euler=(center-camera.location).to_track_quat("-Z","Y").to_euler()
        camera.data.type="ORTHO";camera.data.ortho_scale=radius*3.4
        scene.camera=camera
        bpy.ops.object.light_add(type="AREA",location=center+Vector((2,-3,4))*radius)
        bpy.context.object.data.energy=500;bpy.context.object.data.shape="DISK";bpy.context.object.data.size=radius*4
        bpy.ops.wm.save_as_mainfile(filepath=str(destination/"model.blend"))
        scene.render.filepath=str(destination/"preview.png");bpy.ops.render.render(write_still=True)
        result=dict(ok=True,mode=job["mode"],meshes=len(objects),vertices=sum(len(o.data.vertices) for o in objects),
                    blend=str(destination/"model.blend"),preview=str(destination/"preview.png"))
    elif job["mode"]=="particles":
        spec=job["particles"];animation=job["animation"]
        scene.render.fps=animation["fps"]
        scene.frame_start=1;scene.frame_end=animation["frames"]
        scene.gravity=(0,0,-9.81)
        material=bpy.data.materials.new("映造粒子材质");material.use_nodes=True
        nodes=material.node_tree.nodes;nodes.clear()
        output=nodes.new("ShaderNodeOutputMaterial");emission=nodes.new("ShaderNodeEmission")
        emission.inputs["Color"].default_value=spec["color"];emission.inputs["Strength"].default_value=spec["emission"]
        material.node_tree.links.new(emission.outputs[0],output.inputs["Surface"])
        bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=1,radius=1,location=(0,0,-100))
        instance=bpy.context.object;instance.name="丫丫粒子实例";instance.data.materials.append(material)
        bpy.ops.mesh.primitive_circle_add(vertices=24,radius=.4,fill_type="NGON",location=(0,0,.35))
        emitter=bpy.context.object;emitter.name="映造粒子发射器"
        bpy.ops.object.particle_system_add()
        system=emitter.particle_systems[-1];system.seed=spec["seed"]
        settings=system.settings
        settings.type="EMITTER";settings.physics_type="NEWTON"
        settings.count=spec["count"];settings.frame_start=1;settings.frame_end=animation["frames"]
        settings.lifetime=spec["lifetime"];settings.normal_factor=spec["speed"]
        settings.factor_random=spec["randomness"]
        settings.particle_size=spec["size"];settings.size_random=.5
        settings.render_type="OBJECT";settings.instance_object=instance
        settings.effector_weights.gravity=spec["gravity"]
        emitter.show_instancer_for_render=False
        bpy.ops.object.camera_add(location=(3.2,-5.5,2.7))
        camera=bpy.context.object;camera.name="映造特效相机"
        camera.rotation_euler=(Vector((0,0,.8))-camera.location).to_track_quat("-Z","Y").to_euler()
        camera.data.type="ORTHO";camera.data.ortho_scale=spec["camera_size"];scene.camera=camera
        # Record true simulation frames from the first frame forward.
        frames=[]
        for index in range(animation["frames"]):
            scene.frame_set(index+1)
            name=f"frame-{index:04d}.png"
            scene.render.filepath=str(destination/name);bpy.ops.render.render(write_still=True)
            frames.append(name)
        scene.frame_set(1)
        bpy.ops.wm.save_as_mainfile(filepath=str(destination/"effect.blend"))
        result=dict(ok=True,mode="particles",simulation="Blender EMITTER / NEWTON",seed=spec["seed"],
                    frames=frames,blend=str(destination/"effect.blend"),loop=False,
                    notes=["真实对象粒子与牛顿动力学；未宣称流体、骨骼或引擎原生兼容。",
                           "静态设计绑定作为需求依据；此适配器使用参数颜色和几何粒子，未逐像素复刻设计纹理。"])
    else:raise ValueError("未知固定Blender作业类型。")
    result.update(blender_version=bpy.app.version_string,wall_seconds=time.monotonic()-started,
                  source_sha256=job["source_sha256"])
    (destination/"blender-result.json").write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps(result,ensure_ascii=False),flush=True)


if __name__=="__main__":
    args=sys.argv[sys.argv.index("--")+1:]
    if len(args)!=1:raise ValueError("只接受一个作业文件。")
    main(args[0])
