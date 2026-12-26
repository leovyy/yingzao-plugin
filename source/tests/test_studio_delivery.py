"""离线核对素材交付、已压缩文件回读和工作台下载。"""
from pathlib import Path
import io
import json
import unittest
import zipfile
from urllib.request import Request,urlopen
from unittest.mock import patch
from PIL import Image
from tests import test_genesis_studio as fixture
from workbench_server import WorkbenchServer
import studio_delivery as dl


class Delivery(unittest.TestCase):
    setUp=fixture.Studio.setUp
    go=fixture.Studio.go
    write=fixture.Studio.write
    add=fixture.Studio.add
    base=fixture.Studio.base

    def test_exact_and_idempotent(self):
        a=self.base()
        result=self.write('export',1,base=a,encoding='smallest')
        path=Path(result['path'])
        with Image.open(path) as im:self.assertEqual(im.convert('RGBA').getpixel((2,2)),(12,22,33,0))
        self.assertEqual(result['delivery']['items'][0]['resized'],False)
        self.assertTrue(self.write('export',1,base=a,encoding='smallest')['idempotent'])
        self.assertEqual(self.go('inspect')['current'],a)
        self.assertFalse(result['accepted'])

    def test_zip_order_and_integrity(self):
        a=self.base()
        b=self.add(Image.new('RGB',(7,5),'orange'),1)
        result=self.write('export',2,versions=[b,a])
        path=Path(result['path'])
        with zipfile.ZipFile(path) as z:
            self.assertEqual(len(z.namelist()),2)
            for name,size in zip(z.namelist(),[(7,5),(10,10)]):
                with Image.open(io.BytesIO(z.read(name))) as im:self.assertEqual(im.size,size)
        # 只改测试夹具的交付物，确保损坏文件不会被重用，也不破坏母版。
        path.write_bytes(b'bad')
        with self.assertRaisesRegex(ValueError,'指纹'):self.write('export',2,versions=[b,a])
        self.assertEqual(self.go('inspect')['current'],b)
        self.assertTrue(self.go('preview',base=a)['preview_sha256'])

    def test_invalid_does_not_touch_revision(self):
        a=self.base()
        for args in (dict(versions=[]),dict(versions=[a,a]),dict(versions=['wrong']),dict(versions=[a],base=a),
                     dict(versions=[a],size=[2,3]),dict(base=a,encoding='lossy')):
            with self.assertRaises(ValueError):self.write('export',1,**args)
        self.assertEqual(self.go('inspect')['revision'],1)

    def test_no_write_lock_while_encoding(self):
        a=self.base()
        def change(*args):
            self.write('select',1,base=a)
            return {}
        with patch.object(dl,'prepare',side_effect=change):
            with self.assertRaisesRegex(ValueError,'版本已变化'):
                self.go('export',request_id='concurrent',expected_revision=1,base=a)
        self.assertEqual(self.go('inspect')['revision'],2)

    def test_webp_failure_and_metadata(self):
        from PIL.PngImagePlugin import PngInfo
        def sample(meta=None):
            stream=io.BytesIO()
            Image.new('RGB',(100,100),'blue').save(stream,'PNG',pnginfo=meta)
            return stream.getvalue()
        raw=sample()
        with patch.object(dl.features,'check',return_value=False):
            data,info=dl.encode(raw,'smallest')
        self.assertEqual(info['format'],'png')
        meta=PngInfo();meta.add_text('Title','kept')
        data,info=dl.encode(sample(meta),'smallest')
        self.assertEqual(info['format'],'png')
        with Image.open(io.BytesIO(data)) as pic:self.assertEqual(pic.info['Title'],'kept')

    @unittest.skipUnless(dl.features.check('webp'),'本机 Pillow 未启用 WebP')
    def test_webp_is_actually_lossless(self):
        # 构造含完全透明和半透明的像素，错误地丢弃隐藏 RGB 时必须退回 PNG。
        image=Image.new('RGBA',(256,192),(20,30,40,128))
        image.putpixel((0,0),(91,33,11,0))
        stream=io.BytesIO()
        image.save(stream,'PNG')
        data,info=dl.encode(stream.getvalue(),'smallest')
        with Image.open(io.BytesIO(data)) as result:
            self.assertEqual(result.convert('RGBA').tobytes(),image.tobytes())
            self.assertEqual(info['format'],result.format.lower())
        self.assertLessEqual(len(data),info['png_bytes'])
        self.assertIn('webp-lossless-100',info['encoders_tried'])

    def test_workbench_zip(self):
        a=self.base()
        b=self.add(Image.new('RGB',(50,40),'red'),1)
        server=WorkbenchServer(self.app.root,core=self.app,plugin_mode=True,background_services=False).start()
        self.addCleanup(server.close)
        # 经过真实本地登记和下载入口，客户端下载只依赖受核验的文件编号。
        payload=dict(pid=self.pid,studio=dict(op='export',request_id='zip',expected_revision=2,versions=[a,b]))
        req=Request(server.url+'api/plugin/genesis',data=json.dumps(payload).encode(),
                    headers={'Content-Type':'application/json','Origin':server.origin})
        with urlopen(req,timeout=15) as reply:result=json.load(reply)
        self.assertNotIn('path',result)
        with urlopen(server.url+'api/file/'+result['download'],timeout=15) as resp:data=resp.read()
        self.assertEqual(dl.digest(data),result['sha256'])
        with zipfile.ZipFile(io.BytesIO(data)) as z:self.assertIsNone(z.testzip())
