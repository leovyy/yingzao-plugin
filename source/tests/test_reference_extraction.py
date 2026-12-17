from tests.recognition_fixture import fixture_recognition
import hashlib,io,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from PIL import Image
from plugin_aesthetics import upload,operate
from aesthetic_library import FIELDS,get,image_path
class ReferenceExtractionTests(unittest.TestCase):
 def test_source_bound_extraction_does_not_infer_liking_or_mutate_original(self):
  with tempfile.TemporaryDirectory() as tmp:
   app=SimpleNamespace(root=Path(tmp),store=SimpleNamespace(get=lambda pid:dict(id=pid)))
   image=io.BytesIO();Image.new('RGBA',(64,64),(70,20,80,150)).save(image,'PNG');original=image.getvalue()
   with patch('urllib.request.urlopen',side_effect=AssertionError('no cloud or paid API')):
    row=upload(app,original,'ref.png')['case']
    prepared=operate(app,'prepare_extraction',ident=row['id'],expected_revision=1)
    again=operate(app,'prepare_extraction',ident=row['id'],expected_revision=1)
    self.assertEqual(prepared['job_id'],again['job_id']);self.assertEqual(prepared['inspection_image']['type'],'image')
    analysis=dict(recognition=fixture_recognition(),observations={k:'可见紫色半透明材质' for k in FIELDS},tags=['紫色'],applications=['可爱角色'],hypotheses=['柔和的轮廓'])
    kwargs=dict(ident=row['id'],job_id=prepared['job_id'],expected_revision=prepared['case_revision'],analysis=analysis)
    with self.assertRaises(ValueError):operate(app,'commit_extraction',inspection_sha256='f'*64,**kwargs)
    result=operate(app,'commit_extraction',inspection_sha256=prepared['inspection_sha256'],**kwargs)
    self.assertEqual(result['status'],'analyzed');self.assertEqual(result['user_preference']['value'],'unknown')
    repeated=operate(app,'commit_extraction',inspection_sha256=prepared['inspection_sha256'],**kwargs)
    self.assertEqual(repeated['revision'],result['revision'])
    saved=get(app.root,row['id']);self.assertEqual((Path(app.root)/saved['original']).read_bytes(),original)
    from aesthetic_library import _normalized_pixels
    with Image.open(image_path(app.root,saved,False)) as packed,Image.open(io.BytesIO(original)) as source:
     self.assertEqual(_normalized_pixels(packed)[1],_normalized_pixels(source)[1])
