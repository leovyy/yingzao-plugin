"""交付压缩只使用本机内存样本，检查透明下像素、完整元数据和回退边界。"""
import io
import json
import unittest
from unittest.mock import patch

from PIL import Image
from PIL.PngImagePlugin import PngInfo

from compression_pipeline import chunk, chunks, digest
from studio_lossless import optimize_png


def png(image, **kwargs):
    buf=io.BytesIO()
    image.save(buf,'PNG',**kwargs)
    return buf.getvalue()


class LosslessDelivery(unittest.TestCase):
    def checked(self,original):
        result,report=optimize_png(original)
        self.assertTrue(report['verified'])
        self.assertLessEqual(len(result),len(original))
        self.assertEqual(report['saved_bytes'],len(original)-len(result))
        self.assertEqual(report['bytes'],len(result))
        self.assertEqual(report['original_bytes'],len(original))
        self.assertEqual(report['before_sha256'],digest(original))
        self.assertEqual(report['after_sha256'],digest(result))
        json.dumps(report)
        with Image.open(io.BytesIO(result)) as after,Image.open(io.BytesIO(original)) as before:
            self.assertEqual(after.size,before.size)
            self.assertEqual(after.convert('RGBA').tobytes(),before.convert('RGBA').tobytes())
        for_data=lambda data:[(k,v) for k,v in chunks(data) if k not in (b'IHDR',b'IDAT')]
        self.assertEqual(for_data(result),for_data(original))
        return result,report

    def test_opaque_colour_with_profile_and_text(self):
        info=PngInfo();info.add_text('Author','Yingzao')
        raw=png(Image.new('RGBA',(173,301),(5,7,99,255)),compress_level=0,
                pnginfo=info,icc_profile=b'profile',dpi=(96,96))
        out,report=self.checked(raw)
        self.assertLess(len(out),len(raw))
        self.assertEqual(out[25],2)
        self.assertIn('opaque-rgb',report['method'])

    def test_hidden_rgb_and_strip_boundary(self):
        # 在压缩条带边界两侧放在 alpha=0 下的不同颜色，不能只看可见画面。
        image=Image.new('RGBA',(600,311),(11,117,7,255))
        for y in range(image.height):
            image.putpixel((y,y),(y%256,100,91,0))
            image.putpixel((y+1,y),(y%256,151,77,127))
        out,report=self.checked(png(image,compress_level=0))
        self.assertGreater(report['saved_bytes'],0)
        self.assertEqual(out[25],6)

    def test_preserve_color_type_when_metadata_depends_on_it(self):
        info=PngInfo();info.add(b'sBIT',b'\x08\x08\x08\x08')
        raw=png(Image.new('RGBA',(35,47),'blue'),pnginfo=info,compress_level=0)
        self.assertIn(b'sBIT',raw)
        out,_=self.checked(raw)
        self.assertEqual(out[25],6)
        self.checked(png(Image.new('RGB',(133,208),'red'),transparency=(255,0,0),compress_level=0))

    def test_protected_original_and_unsupported_encoding(self):
        raw=png(Image.new('RGB',(43,27),'green'),compress_level=0)
        for kind in (b'caBX',b'dSIG'):
            signed=raw[:33]+chunk(kind,b'content provenance')+raw[33:]
            encoded,report=self.checked(signed)
            self.assertEqual(encoded,signed)
            self.assertEqual(report['method'],'original-protected')
        palette=png(Image.new('P',(3,3)))
        self.assertEqual(self.checked(palette)[0],palette)

    def test_small_and_degenerate_dimensions(self):
        for mode in ('L','LA','RGB','RGBA'):
            for size in ((1,1),(9,1),(1,43)):
                self.checked(png(Image.new(mode,size)))

    def test_corruption_and_animation_do_not_pass(self):
        image=Image.new('RGBA',(5,5),'green')
        raw=png(image)
        animation=png(image,save_all=True,append_images=[Image.new('RGBA',image.size,'blue')])
        for invalid in (b'not png',raw[:-1],raw[:-4]+bytes(4),animation):
            with self.assertRaises(ValueError):optimize_png(invalid)

    def test_mismatched_candidate_is_blocked(self):
        # 即使错误的候选格式正确、体积更小，也必须拦截。
        raw=png(Image.new('RGB',(40,22),'red'),compress_level=0)
        other=png(Image.new('RGB',(40,22),'blue'))
        payload=b''.join(b for t,b in chunks(other) if t==b'IDAT')
        with patch('studio_lossless._encodings',return_value=[('test',payload)]):
            with self.assertRaisesRegex(ValueError,'不一致'):optimize_png(raw)
