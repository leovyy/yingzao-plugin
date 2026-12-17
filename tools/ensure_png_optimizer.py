"""Maintainer-only acquisition of the already locked official PNG optimizer."""
import argparse,hashlib,io,json,urllib.request,zipfile
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]


def verify():
    folder=ROOT/'source/third_party/oxipng';lock=json.loads((folder/'SOURCE.json').read_text(encoding='utf-8'))
    binary=folder/'oxipng.exe'
    if not binary.is_file() or hashlib.sha256(binary.read_bytes()).hexdigest()!=lock['binary_sha256']:
        raise ValueError('Locked OxiPNG binary missing or changed; run tools/ensure_png_optimizer.py before building.')
    return binary,lock


def ensure():
    folder=ROOT/'source/third_party/oxipng';lock=json.loads((folder/'SOURCE.json').read_text(encoding='utf-8'));binary=folder/'oxipng.exe'
    if binary.exists():return verify()
    if lock['repository']!='https://github.com/oxipng/oxipng' or lock['version']!='10.2.1':raise ValueError('Review the changed upstream pin before downloading.')
    url=lock['repository']+'/releases/download/v'+lock['version']+'/oxipng-'+lock['version']+'-x86_64-pc-windows-msvc.zip'
    with urllib.request.urlopen(urllib.request.Request(url,headers={'User-Agent':'Yingzao-private-build'}),timeout=25) as response:data=response.read(4_000_001)
    if len(data)>4_000_000 or hashlib.sha256(data).hexdigest()!=lock['archive_sha256']:raise ValueError('Official archive hash mismatch; nothing installed.')
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        names=[n for n in archive.namelist() if Path(n).name=='oxipng.exe']
        if len(names)!=1 or archive.getinfo(names[0]).file_size>10_000_000:raise ValueError('Unexpected official archive layout.')
        raw=archive.read(names[0])
    if hashlib.sha256(raw).hexdigest()!=lock['binary_sha256']:raise ValueError('Official executable hash mismatch; nothing installed.')
    with binary.open('xb') as stream:stream.write(raw)
    return verify()


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--verify-only',action='store_true');args=p.parse_args()
    binary,lock=verify() if args.verify_only else ensure()
    print(json.dumps(dict(path=str(binary),version=lock['version'],sha256=lock['binary_sha256'],license=lock['license'])))
