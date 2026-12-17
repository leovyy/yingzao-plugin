import hashlib
from pathlib import Path
import tempfile
import unittest
from PIL import Image
from production_store import ProductionStore
from production_engine import import_result
from model_workflow import signature,current_model,approve


class ModelDeliveryFileTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.store=ProductionStore(self.root)
        p=self.store.create("制作一个3D模型")
        p=self.store.add_asset(p["id"],dict(name="测试模型",prompt="静态模型",kind="illustration",size="256x256",delivery_size="32x32"))
        self.pid,self.aid=p["id"],p["assets"][0]["id"]
        image=self.root/"source.png";Image.new("RGBA",(32,32),(200,100,50,160)).save(image)
        p=import_result(self.store,self.pid,self.aid,image)
        a=p["assets"][0]
        folder=self.store.directory(self.pid)/"models"/"fixture";folder.mkdir(parents=True)
        (folder/"model.blend").write_bytes(b"BLENDER_synthetic_fixture")
        (folder/"model.glb").write_bytes(b"glTF_synthetic_fixture")
        Image.new("RGBA",(32,32),(200,100,50,160)).save(folder/"preview.png")
        files={k:str((folder/f).relative_to(self.store.directory(self.pid))).replace("\\","/")
               for k,f in (("blend","model.blend"),("glb","model.glb"),("preview","preview.png"))}
        model=dict(files,source_version=a["current_version"],signature=signature(a),input_revision=p["input_revision"],notes=["合成夹具，不是实测建模质量"],
                   sha256={k:hashlib.sha256(self.store.file(self.pid,v).read_bytes()).hexdigest() for k,v in files.items()})
        rid=self.store.start(self.pid,"modeling",self.aid)
        self.store.finish(self.pid,rid,delivery_output={"kind":"model3d","output":model})
        self.folder=folder
    def test_missing_model_file_prevents_single_and_whole_acceptance(self):
        (self.folder/"model.glb").unlink()
        with self.assertRaisesRegex(ValueError,"产物缺失"):
            self.store.lock_asset(self.pid,self.aid,True)
        with self.assertRaisesRegex(ValueError,"产物缺失"):
            self.store.complete_all(self.pid)
    def test_tampered_model_prevents_acceptance(self):
        (self.folder/"model.blend").write_bytes(b"tampered")
        with self.assertRaisesRegex(ValueError,"已修改"):
            self.store.lock_asset(self.pid,self.aid,True)
    def test_stale_publication_never_replaces_accepted_candidate(self):
        p=self.store.get(self.pid);a=p["assets"][0]
        saved=current_model(p,a)
        self.store.change(self.pid,lambda doc:doc["assets"][0]["model_outputs"].append(dict(saved,stale=True,notes=["晚回旧作业"])))
        p=self.store.get(self.pid);p["assets"][0]["locked"]=True
        self.assertNotEqual(current_model(p,p["assets"][0])["notes"],["晚回旧作业"])
    def test_unknown_request_blocks_design_approval(self):
        rid=self.store.start(self.pid,"model_planning",self.aid)
        self.store.finish(self.pid,rid,error="unknown",uncertain=True)
        with self.assertRaises(ValueError):approve(self.store,self.pid,[self.aid])

if __name__=="__main__":unittest.main()
