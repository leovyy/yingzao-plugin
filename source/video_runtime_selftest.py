"""Exercise the installed video path offline with synthetic media, never user data."""
import json
from pathlib import Path
import subprocess
import tempfile
import threading


def run(path):
    result={'ok':False,'network_used':False,'user_media_used':False}
    try:
        from PIL import Image
        from video_feed import compress,resolve_executable
        from video_runtime import component_lock
        executable,origin=resolve_executable()
        if origin!='bundled':raise ValueError('Self-test requires the bundled component.')
        with tempfile.TemporaryDirectory() as temporary:
            folder=Path(temporary);image=folder/'fixture.bmp';video=folder/'fixture.mp4';output=folder/'compressed.mp4'
            Image.effect_noise((640,360),50).convert('RGB').save(image)
            version=subprocess.check_output([executable,'-version'],stderr=subprocess.STDOUT,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0),timeout=15).decode()
            if 'ffmpeg version '+component_lock()['version'] not in version:raise ValueError('Unexpected FFmpeg version.')
            subprocess.run([executable,'-v','error','-loop','1','-i',str(image),'-t','2','-r','20',
                '-c:v','libx264','-pix_fmt','yuv420p','-crf','12',str(video)],check=True,timeout=30,
                creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0),stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            from hashlib import sha256
            storyboard,info=compress(video,output,sha256(video.read_bytes()).hexdigest(),threading.Event())
            assert len(info['sample_times'])==6 and info['bytes_after']<info['bytes_before'] and storyboard.startswith(b'\x89PNG')
            result.update(ok=True,origin=origin,version=component_lock()['version'],**info)
    except Exception as exc:result.update(error_type=type(exc).__name__,message=str(exc)[:300])
    Path(path).write_text(json.dumps(result,indent=2),'utf-8')
    return 0 if result['ok'] else 1
