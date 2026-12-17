"""Real codec checks, including metadata and invisible RGB; no art acceptance."""
import io,unittest
from unittest.mock import patch
from PIL import Image,ImageCms,PngImagePlugin
from compression_pipeline import optimize_png,chunks,rgba


class CompressionPipelineTests(unittest.TestCase):
    def test_large_png_streams_filters_and_keeps_hidden_rgba_icc_and_metadata(self):
        import cv2
        before=self.image()
        with patch('compression_pipeline.LARGE_PNG_PIXELS',1),patch.object(cv2,'imencode',side_effect=AssertionError('Large atlas must not allocate full filter-search arrays')):
            after,proof=optimize_png(before)
        self.assertEqual(rgba(before),rgba(after));self.assertLessEqual(len(after),len(before))
        self.assertEqual(proof['engine'],'png-streamed-large-deflate');self.assertFalse(proof['full_frame_filter_search'])
        self.assertEqual([(k,v) for k,v in chunks(before) if k!=b'IDAT'],[(k,v) for k,v in chunks(after) if k!=b'IDAT'])

    def image(self,mode='RGBA'):
        image=Image.new('RGBA',(96,64))
        image.putdata([((x*7)%256,(y*11)%256,(x+y*3)%256,0 if x%5==0 else 255) for y in range(64) for x in range(96)])
        if mode=='P':image=image.convert('P',palette=Image.Palette.ADAPTIVE,colors=64)
        metadata=PngImagePlugin.PngInfo();metadata.add_text('Author','Synthetic codec fixture')
        out=io.BytesIO();image.save(out,'PNG',compress_level=0,pnginfo=metadata,icc_profile=ImageCms.ImageCmsProfile(ImageCms.createProfile('sRGB')).tobytes(),dpi=(96,96));return out.getvalue()

    def test_real_filters_preserve_every_rgba_pixel_icc_and_metadata(self):
        before=self.image();after,proof=optimize_png(before)
        self.assertEqual(rgba(before),rgba(after));self.assertLess(len(after),len(before))
        self.assertTrue(proof['lossless']);self.assertTrue(proof['icc_preserved'])
        self.assertTrue(any(s.startswith('opencv-libpng') or s=='locked-oxipng' for s in proof['encoders_tried']))
        self.assertEqual([(k,v) for k,v in chunks(before) if k!=b'IDAT'],[(k,v) for k,v in chunks(after) if k!=b'IDAT'])
        with Image.open(io.BytesIO(before)) as a,Image.open(io.BytesIO(after)) as b:self.assertEqual(a.convert('RGBA').tobytes(),b.convert('RGBA').tobytes())

    def test_palette_header_and_transparency_are_not_replaced_by_rgba_header(self):
        before=self.image('P');after,proof=optimize_png(before)
        self.assertEqual(rgba(before),rgba(after));self.assertLessEqual(len(after),len(before))
        self.assertEqual(next(v for k,v in chunks(before) if k==b'IHDR'),next(v for k,v in chunks(after) if k==b'IHDR'))

    def test_explicit_portable_path_never_calls_native_filter_encoder(self):
        import cv2
        with patch.object(cv2,'imencode',side_effect=AssertionError('Portable only')):after,proof=optimize_png(self.image(),engine=False)
        self.assertEqual(proof['encoders_tried'],['png-deflate']);self.assertTrue(proof['lossless'])

    def test_static_optimizer_rejects_multiframe_input(self):
        first=Image.new('RGBA',(8,8),'red');second=Image.new('RGBA',(8,8),'blue');out=io.BytesIO();first.save(out,'PNG',save_all=True,append_images=[second],duration=100,loop=0)
        with self.assertRaisesRegex(ValueError,'动画素材'):optimize_png(out.getvalue())


if __name__=='__main__':unittest.main()
