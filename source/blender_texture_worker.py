"""Owned-scene texture capture, CPU projection and native delivery. No AI calls.

Independent implementation; inspected upstream projects are method references,
not bundled source. Run only from the controlled Blender queue or a host-owned
isolated scene. UVs, evaluated geometry and camera data are frozen per capture.
"""
import copy,json,math,time
from pathlib import Path
import numpy as np
from texture_projection import identity,digest,file_sha,owned,resolution,pixels,sample,camera_project

def _bpy():
    import bpy
    return bpy

def _write(path,value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_suffix('.tmp');temp.write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8');temp.replace(path)

def _array(path):
    bpy=_bpy();im=bpy.data.images.load(str(path),check_existing=False)
    try:
        im.colorspace_settings.name='Non-Color';a=np.empty(len(im.pixels),np.float32);im.pixels.foreach_get(a)
        return a.reshape(im.size[1],im.size[0],4).copy()
    finally:bpy.data.images.remove(im)

def _save(path,array):
    bpy=_bpy();array=np.asarray(array,dtype=np.float32);h,w=array.shape[:2]
    if array.ndim==2:array=np.repeat(array[:,:,None],4,axis=2);array[:,:,3]=1
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    im=bpy.data.images.new('Yingzao texture output',width=w,height=h,alpha=True)
    try:
        im.colorspace_settings.name='Non-Color';im.pixels.foreach_set(np.clip(array,0,1).ravel());im.filepath_raw=str(path);im.file_format='PNG';im.save()
    finally:bpy.data.images.remove(im)
    return dict(file=path.name,sha256=file_sha(path),size=[w,h])

def _geometry(scene,collection):
    bpy=_bpy();col=bpy.data.collections.get(collection)
    if col is None or col not in scene.collection.children_recursive and col!=scene.collection:raise ValueError('Collection not in owned scene')
    graph=bpy.context.evaluated_depsgraph_get();result=[]
    for obj in sorted(col.all_objects,key=lambda o:o.name):
        if obj.type!='MESH':continue
        evaluated=obj.evaluated_get(graph);mesh=evaluated.to_mesh()
        try:
            mesh.calc_loop_triangles();uv=mesh.uv_layers.active
            if not uv:raise ValueError('Mesh requires existing UVs: '+obj.name)
            normal_matrix=evaluated.matrix_world.to_3x3().inverted().transposed()
            triangles=[]
            for t in mesh.loop_triangles:
                triangles.append(dict(points=[list(evaluated.matrix_world@mesh.vertices[i].co) for i in t.vertices],uv=[list(uv.data[i].uv) for i in t.loops],normal=list((normal_matrix@t.normal).normalized())))
            if not triangles:raise ValueError('Empty model: '+obj.name)
            result.append(dict(name=obj.name,uv_name=uv.name,triangles=triangles))
        finally:evaluated.to_mesh_clear()
    if not result:raise ValueError('No owned meshes')
    return result

def _camera(scene,name,width,height):
    bpy=_bpy();cam=scene.objects.get(name)
    if not cam or cam.type!='CAMERA':raise ValueError('Explicit owned camera required: '+name)
    if cam.data.type not in ('ORTHO','PERSP'):raise ValueError('Only orthographic/perspective cameras supported')
    p=cam.calc_matrix_camera(bpy.context.evaluated_depsgraph_get(),x=width,y=height,scale_x=scene.render.pixel_aspect_x,scale_y=scene.render.pixel_aspect_y)
    return dict(name=name,type=cam.data.type,projection=[list(r) for r in p],view_matrix=[list(r) for r in cam.matrix_world.inverted()],matrix_world=[list(r) for r in cam.matrix_world],position=list(cam.matrix_world.translation),direction=list(cam.matrix_world.to_quaternion()@__import__('mathutils').Vector((0,0,-1))),size=[width,height])

def _base(obj,size):
    bpy=_bpy()
    if len(obj.data.materials)!=1:raise ValueError('Bake multiple material slots to one explicit UV color map first: '+obj.name)
    mat=obj.data.materials[0]
    if not mat or not mat.use_nodes:raise ValueError('Explicit node material required: '+obj.name)
    shader=next((n for n in mat.node_tree.nodes if n.type=='BSDF_PRINCIPLED'),None)
    if not shader:raise ValueError('This worker preserves a Principled material; unsupported shader: '+obj.name)
    socket=shader.inputs['Base Color']
    if not socket.is_linked:
        rgba=np.array(socket.default_value,np.float32)
        rgba[:3]=np.where(rgba[:3]<=.0031308,rgba[:3]*12.92,1.055*np.maximum(rgba[:3],0)**(1/2.4)-.055)
        return np.broadcast_to(rgba,(size,size,4)).copy()
    tex=socket.links[0].from_node
    if tex.type!='TEX_IMAGE' or tex.image is None:raise ValueError('Bake procedural base color before capture: '+obj.name)
    if tex.inputs['Vector'].is_linked:
        source=tex.inputs['Vector'].links[0].from_node
        if source.type!='UVMAP' or source.uv_map not in ('',obj.data.uv_layers.active.name):raise ValueError('Base image must use the frozen active UV map')
    im=tex.image;old=im.colorspace_settings.name
    try:
        im.colorspace_settings.name='Non-Color';data=np.empty(len(im.pixels),np.float32);im.pixels.foreach_get(data);data=data.reshape(im.size[1],im.size[0],4)
        x,y=np.meshgrid((np.arange(size)+.5)/size,(np.arange(size)+.5)/size)
        return sample(data,np.column_stack((x.ravel(),y.ravel()))).reshape(size,size,4)
    finally:im.colorspace_settings.name=old

def _load_pack(root,pack_id,scene):
    folder=owned(root,'texture/'+identity(pack_id));path=folder/'capture.json'
    value=json.loads(path.read_text(encoding='utf-8'))
    if digest(_geometry(scene,value['collection']))!=value['geometry_sha256']:raise ValueError('Mesh, UV or pose changed since capture; original views retained')
    for v in value['views']:
        if _camera(scene,v['name'],*v['size'])!=v['camera']:raise ValueError('Captured camera changed: '+v['id'])
    for f in value['files']:
        if file_sha(owned(folder,f['file']))!=f['sha256']:raise ValueError('Captured texture input changed: '+f['file'])
    return folder,value

def capture(root,scene,data):
    bpy=_bpy();folder=owned(root,'texture/'+identity(data['pack_id']));folder.mkdir(parents=True,exist_ok=True)
    fingerprint=digest(data)
    if (folder/'capture.json').exists():
        _,prior=_load_pack(root,data['pack_id'],scene)
        if prior['request_sha256']!=fingerprint:raise ValueError('Capture ID reused with different input')
        return dict(prior,idempotent=True)
    geometry=_geometry(scene,data['collection']);size=resolution(data['texture_resolution'])
    selected=data.get('objects') or [r['name'] for r in geometry]
    if not selected or set(selected)-{r['name'] for r in geometry}:raise ValueError('Texture target outside collection')
    views=data['views']
    if not isinstance(views,list) or not 1<=len(views)<=12:raise ValueError('Need 1..12 explicit camera views')
    if len({identity(v['id']) for v in views})!=len(views):raise ValueError('Duplicate view IDs')
    files=[];targets=[]
    for i,row in enumerate(geometry):
        if row['name'] not in selected:continue
        key='object-'+str(i);base=_base(scene.objects[row['name']],size)
        coverage_map=np.zeros((size,size),bool);interiors=np.zeros((size,size),bool)
        for triangle in row['triangles']:
            xy,bary=pixels(triangle['uv'],size)
            if len(xy):
                inside=xy[np.min(bary,axis=1)>1e-7]
                if len(inside) and interiors[inside[:,1],inside[:,0]].any():raise ValueError('Overlapping UV interiors; unwrap a unique target before texturing')
                if len(inside):interiors[inside[:,1],inside[:,0]]=True
                coverage_map[xy[:,1],xy[:,0]]=True
        if not coverage_map.any():raise ValueError('UVs cover no target pixels: '+row['name'])
        f=_save(folder/(key+'-base.png'),base);files.append(f)
        mask=np.zeros((size,size),np.float32)
        protected=data.get('protected_masks',{}).get(row['name'])
        if protected:
            path=owned(root,protected['file'])
            if file_sha(path)!=protected['sha256']:raise ValueError('Protected UV mask changed')
            raw=_array(path)
            if raw.shape[:2]!=(size,size):raise ValueError('Protected mask size differs from frozen UV texture')
            mask=raw[:,:,0]
        pf=_save(folder/(key+'-protected.png'),mask);files.append(pf)
        targets.append(dict(name=row['name'],key=key,base=f['file'],protected=pf['file']))
    old_camera=scene.camera;old_resolution=(scene.render.resolution_x,scene.render.resolution_y,scene.render.resolution_percentage)
    old_path=scene.render.filepath;old_transparent=scene.render.film_transparent;old_format=scene.render.image_settings.file_format
    old_color=(scene.view_settings.view_transform,scene.view_settings.look,scene.view_settings.exposure,scene.view_settings.gamma)
    old_mode=scene.render.image_settings.color_mode;old_nodes=scene.use_nodes
    hide={o:o.hide_render for o in scene.objects};owned_names={r['name'] for r in geometry};captured=[];temporary=[]
    try:
        scene.render.resolution_percentage=100;scene.render.film_transparent=True;scene.render.image_settings.file_format='PNG';scene.render.image_settings.color_mode='RGBA';scene.use_nodes=False
        if data.get('render_mode','base_color') not in ('base_color','beauty'):raise ValueError('Unknown capture render mode')
        if data.get('render_mode','base_color')=='base_color':
            scene.view_settings.view_transform='Standard';scene.view_settings.look='None';scene.view_settings.exposure=0;scene.view_settings.gamma=1
            for target in targets:
                obj=scene.objects[target['name']];original=obj.data;mesh=original.copy();obj.data=mesh
                mat=bpy.data.materials.new('Yingzao temporary albedo');mat.use_nodes=True;nodes=mat.node_tree.nodes;nodes.clear()
                tex=nodes.new('ShaderNodeTexImage');im=bpy.data.images.load(str(folder/target['base']),check_existing=False);im.colorspace_settings.name='sRGB';tex.image=im
                uv=nodes.new('ShaderNodeUVMap');uv.uv_map=mesh.uv_layers.active.name;mat.node_tree.links.new(uv.outputs['UV'],tex.inputs['Vector'])
                emission=nodes.new('ShaderNodeEmission');out=nodes.new('ShaderNodeOutputMaterial');mat.node_tree.links.new(tex.outputs['Color'],emission.inputs['Color']);mat.node_tree.links.new(emission.outputs[0],out.inputs['Surface'])
                mesh.materials.clear();mesh.materials.append(mat);temporary.append((obj,original,mesh,mat,im))
        for obj in scene.objects:
            if obj.type=='MESH':obj.hide_render=obj.name not in owned_names
        for v in views:
            width,height=v['size']
            if type(width)is not int or type(height)is not int or not 32<=width<=4096 or not 32<=height<=4096:raise ValueError('View dimensions must be 32..4096')
            camera=_camera(scene,v['camera'],width,height);scene.camera=scene.objects[v['camera']]
            scene.render.resolution_x=width;scene.render.resolution_y=height
            path=folder/(v['id']+'-render.png');scene.render.filepath=str(path)
            bpy.ops.render.render(write_still=True,scene=scene.name)
            f=dict(file=path.name,sha256=file_sha(path),size=[width,height]);files.append(f)
            captured.append(dict(id=v['id'],name=v['camera'],camera=camera,size=[width,height],render=f['file'],render_sha256=f['sha256']))
    finally:
        scene.camera=old_camera;scene.render.resolution_x,scene.render.resolution_y,scene.render.resolution_percentage=old_resolution
        scene.render.filepath=old_path;scene.render.film_transparent=old_transparent;scene.render.image_settings.file_format=old_format
        scene.view_settings.view_transform,scene.view_settings.look,scene.view_settings.exposure,scene.view_settings.gamma=old_color
        scene.render.image_settings.color_mode=old_mode;scene.use_nodes=old_nodes
        for obj,value in hide.items():obj.hide_render=value
        for obj,original,mesh,mat,im in temporary:
            obj.data=original;bpy.data.meshes.remove(mesh);bpy.data.materials.remove(mat);bpy.data.images.remove(im)
    value=dict(schema=1,pack_id=data['pack_id'],request_sha256=fingerprint,collection=data['collection'],geometry_sha256=digest(geometry),geometry=geometry,targets=targets,views=captured,texture_resolution=size,files=files,render_basis=data.get('render_mode','base_color'),warning='Beauty capture includes lighting and must not be silently treated as relightable albedo',model_calls=0)
    _write(folder/'capture.json',value);return value

def project(root,scene,data):
    bpy=_bpy();from mathutils import Vector
    from mathutils.bvhtree import BVHTree
    folder,pack=_load_pack(root,data['pack_id'],scene);size=pack['texture_resolution']
    vertices=[];faces=[]
    for obj in pack['geometry']:
        for t in obj['triangles']:
            start=len(vertices);vertices.extend(t['points']);faces.append((start,start+1,start+2))
    bvh=BVHTree.FromPolygons(vertices,faces,all_triangles=True)
    vertices=np.asarray(vertices);extent=max(float(np.linalg.norm(vertices.max(0)-vertices.min(0))),1e-6);epsilon=extent*1e-5
    chosen=[]
    if len({item['view_id'] for item in data['images']})!=len(data['images']):raise ValueError('Duplicate edited view IDs')
    if len({item['view_id'] for item in data['images']})!=len(data['images']):raise ValueError('Duplicate projected views')
    for item in data['images']:
        view=next((v for v in pack['views'] if v['id']==item['view_id']),None)
        if not view:raise ValueError('Unknown captured view')
        path=owned(root,item['file'])
        if file_sha(path)!=item['sha256']:raise ValueError('Edited view SHA changed')
        image=_array(path)
        if list(image.shape[1::-1])!=view['size']:raise ValueError('Edited view dimensions differ from captured camera')
        if item.get('mask'):
            mask_path=owned(root,item['mask']['file'])
            if file_sha(mask_path)!=item['mask']['sha256']:raise ValueError('Edit mask SHA changed')
            mask=_array(mask_path)
            if mask.shape[:2]!=image.shape[:2]:raise ValueError('View mask dimensions differ')
            image[:,:,3]*=mask[:,:,0]
        chosen.append((view,image))
    if not chosen:raise ValueError('No real edited views; no projection performed')
    results=[]
    for target in pack['targets']:
        geo=next(r for r in pack['geometry'] if r['name']==target['name']);base=_array(folder/target['base']);protected=_array(folder/target['protected'])[:,:,0]>.5
        total=np.zeros((size,size),np.float64);color=np.zeros((size,size,4),np.float64);second=np.zeros((size,size,3),np.float64);surface=np.zeros((size,size),bool)
        for t in geo['triangles']:
            xy,bary=pixels(t['uv'],size)
            if not len(xy):continue
            x,y=xy.T;surface[y,x]=True;points=bary@np.asarray(t['points']);normal=np.asarray(t['normal'])
            for view,image in chosen:
                camera=view['camera'];uv,valid=camera_project(points,camera['projection'],camera['view_matrix'])
                origin=np.asarray(camera['position']);direction=np.asarray(camera['direction'])
                toward=(origin-points) if camera['type']=='PERSP' else np.tile(-direction,(len(points),1))
                toward/=np.maximum(np.linalg.norm(toward,axis=1)[:,None],1e-10)
                angle=np.maximum(0,toward@normal);valid&=(angle>.15)&~protected[y,x]
                for index in np.flatnonzero(valid):
                    p=points[index];ray_origin=p+toward[index]*(extent*2 if camera['type']=='ORTHO' else float(np.linalg.norm(origin-p)))
                    hit,_,_,distance=bvh.ray_cast(Vector(ray_origin),Vector(-toward[index]))
                    if hit is None or np.linalg.norm(np.asarray(hit)-p)>epsilon*4:valid[index]=False
                rgba=sample(image,uv);weight=valid*angle**3*rgba[:,3]
                edge=np.clip(np.minimum.reduce((uv[:,0],uv[:,1],1-uv[:,0],1-uv[:,1]))/.03,0,1);weight*=edge
                color[y,x]+=rgba*weight[:,None];total[y,x]+=weight;second[y,x]+=rgba[:,:3]**2*weight[:,None]
        write=(total>1e-8)&~protected;output=base.copy();output[write]=color[write]/total[write,None];output[:,:,3]=base[:,:,3]
        if not np.array_equal(output[protected],base[protected]):raise ValueError('Protected pixels changed')
        coverage_map=write.astype(np.float32);variance=np.zeros((size,size),np.float32)
        variance[write]=np.sqrt(np.maximum(0,(second[write]/total[write,None]-(color[write,:3]/total[write,None])**2).mean(1)))
        prefix=target['key']+'-'+identity(data['operation_id'])
        out=_save(folder/(prefix+'-color.png'),output);cover=_save(folder/(prefix+'-coverage.png'),coverage_map);seam=_save(folder/(prefix+'-disagreement.png'),variance)
        results.append(dict(object=target['name'],color=out,coverage=cover,disagreement=seam,surface_pixels=int(surface.sum()),projected_pixels=int((write&surface).sum()),uncovered_editable_pixels=int((surface&~write&~protected).sum()),protected_diff_pixels=0,mean_view_disagreement=float(variance[write].mean()) if write.any() else None))
    if not any(r['projected_pixels'] for r in results):raise ValueError('No visible editable surface covered; projection not accepted')
    result=dict(schema=1,pack_id=pack['pack_id'],operation_id=data['operation_id'],geometry_sha256=pack['geometry_sha256'],results=results,inputs=data['images'],model_calls=0,visual_acceptance=False,coverage_is_not_quality=True)
    _write(folder/('projection-'+identity(data['operation_id'])+'.json'),result);return result

def bake(root,scene,data):
    bpy=_bpy();folder,pack=_load_pack(root,data['pack_id'],scene)
    projection=json.loads((folder/('projection-'+identity(data['projection_id'])+'.json')).read_text(encoding='utf-8'))
    for r in projection['results']:
        if file_sha(folder/r['color']['file'])!=r['color']['sha256']:raise ValueError('Projected texture changed before delivery')
    output=folder/('delivery-'+identity(data['operation_id']));output.mkdir(exist_ok=False)
    bpy.ops.wm.save_as_mainfile(filepath=str(output/'before-texture.blend'))
    for r in projection['results']:
        obj=scene.objects[r['object']];obj.data=obj.data.copy();mat=obj.data.materials[0].copy();obj.data.materials[0]=mat
        shader=next(n for n in mat.node_tree.nodes if n.type=='BSDF_PRINCIPLED')
        image=bpy.data.images.load(str(folder/r['color']['file']),check_existing=False);image.colorspace_settings.name='sRGB';image.pack()
        tex=mat.node_tree.nodes.new('ShaderNodeTexImage');tex.image=image;mat.node_tree.links.new(tex.outputs['Color'],shader.inputs['Base Color'])
        uv=mat.node_tree.nodes.new('ShaderNodeUVMap');uv.uv_map=obj.data.uv_layers.active.name;mat.node_tree.links.new(uv.outputs['UV'],tex.inputs['Vector'])
    if digest(_geometry(scene,pack['collection']))!=pack['geometry_sha256']:raise ValueError('Native delivery changed geometry/UV')
    bpy.ops.wm.save_as_mainfile(filepath=str(output/'textured.blend'))
    files=[dict(file='textured.blend',sha256=file_sha(output/'textured.blend'))]
    if data.get('export_glb'):
        old_selected=list(bpy.context.selected_objects);old_active=bpy.context.view_layer.objects.active
        try:
            for obj in bpy.context.view_layer.objects:obj.select_set(False)
            for r in pack['geometry']:scene.objects[r['name']].select_set(True)
            bpy.ops.export_scene.gltf(filepath=str(output/'textured.glb'),export_format='GLB',use_selection=True,export_animations=False)
            files.append(dict(file='textured.glb',sha256=file_sha(output/'textured.glb')))
        finally:
            for obj in bpy.context.view_layer.objects:obj.select_set(False)
            for obj in old_selected:obj.select_set(True)
            bpy.context.view_layer.objects.active=old_active
    report=dict(pack_id=pack['pack_id'],operation_id=data['operation_id'],method='UV_space_raster_projection',existing_noncolor_shader_inputs_preserved=True,files=files,model_calls=0,visual_acceptance=False,target_engine_readback=False)
    _write(output/'delivery.json',report);return report

def execute(root,scene,kind,data):
    root=Path(root).resolve()
    if _bpy().context.scene!=scene:raise ValueError('Owned scene must be active for evaluated geometry')
    if scene.get('yingzao_session_root')!=str(root):raise ValueError('Explicit owned scene/session required')
    if kind not in ('texture_capture','texture_project','texture_bake'):raise ValueError('Unknown texture command')
    result={'texture_capture':capture,'texture_project':project,'texture_bake':bake}[kind](root,scene,data)
    path=owned(root,'texture/'+identity(data['pack_id'])+'/result-'+identity(data['operation_id'])+'.json');_write(path,result)
    return dict(file=path.relative_to(root).as_posix(),sha256=file_sha(path),model_calls=0)
