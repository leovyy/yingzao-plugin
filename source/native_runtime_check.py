"""Exercise real codecs while a real MCP stdin pipe stays open. No user data."""
import hashlib,io,sys,tempfile,threading,time
from pathlib import Path

def check():
    from process_lifetime import Lifetime
    from code_assets import code_asset
    ready=threading.Event()
    class Input:
        def fileno(self):
            fd=sys.stdin.fileno();ready.set();return fd
    with tempfile.TemporaryDirectory(prefix='yingzao-native-check-') as folder:
        lifetime=Lifetime(folder,'api-plugin-mcp')
        reader=threading.Thread(target=lambda:list(lifetime.lines(Input(),65536)),daemon=True)
        reader.start()
        if not ready.wait(3):raise RuntimeError('Native check stdin reader did not start')
        # Ensure the reader can enter its wait before native initialization.
        time.sleep(.05)
        try:
            from PIL import Image
            from compression_pipeline import optimize_png,rgba
            image=Image.new('RGBA',(32,24))
            image.putdata([((x*9)%256,(y*13)%256,(x+y)%256,0 if x%5==0 else 255) for y in range(24) for x in range(32)])
            buffer=io.BytesIO();image.save(buffer,'PNG',compress_level=0)
            before=buffer.getvalue();after,proof=optimize_png(before)
            if rgba(before)!=rgba(after) or not proof['lossless'] or len(after)>len(before):raise RuntimeError('Native PNG check changed pixels')
            if not any(s.startswith('opencv-libpng') or s=='locked-oxipng' for s in proof['encoders_tried']):raise RuntimeError('Native PNG encoder unavailable')
            implementation=code_asset('compression_pipeline.py')
            # Exercise the real frame packer and compact exporter from frozen PYZ.
            from title_theme_motion import prepare,frame
            from title_scene_delivery import package
            from title_compact_runtime import export
            from title_animation import sha
            source=Path(folder)/'base.png';image.save(source)
            state=prepare(image,'dragon_glow');paths=[]
            for i in range(20):
                path=Path(folder)/f'raw-{i}.png';frame(state,i/20).save(path);paths.append(path)
            sequence=package(paths,Path(folder)/'sequence',dict(frames=20,fps=10,flames=False),source_sha256=sha(source),base_source=source,provenance=dict(kind='synthetic_frozen_self_check'),renderer='source-bound-material-1')
            compact=export(sequence['folder'],(16,12))
            if not sequence['technical']['ok'] or compact['technical']['frames']!=20:raise RuntimeError('Frozen sequence self-check failed')
            return dict(verified=True,stdin_reader_started=True,rgba_exact=True,engine=proof['engine'],
                        encoders_tried=proof['encoders_tried'],implementation_sha256=hashlib.sha256(implementation.read_bytes()).hexdigest(),native_sequence_verified=True,sequence_frames=20)
        finally:lifetime.close()
