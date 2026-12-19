"""从已下载的官方映造包提取本地对象分离模型。不会联网。"""
import argparse
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile


def install(archive):
    root = Path(__file__).resolve().parents[1] / 'source' / 'third_party'
    models = json.loads((root / 'efficient_sam/SOURCE.json').read_text('utf8'))['files']
    expected = {'efficient_sam/' + n: models[n] for n in
                ('efficientsam_ti_encoder.onnx', 'efficientsam_ti_decoder.onnx')}
    expected['rembg/u2netp.onnx'] = json.loads((root / 'rembg/SOURCE.json').read_text('utf8'))['sha256']
    pending = []
    # 只取三个固定相对路径，所有模型先校验再落盘，不覆盖本地改动。
    with ZipFile(archive) as bundle:
        for rel, digest in expected.items():
            path = root / rel
            if not path.resolve().is_relative_to(root.resolve()):
                raise ValueError('模型路径超出目标目录')
            entry = bundle.getinfo('runtime/_internal/third_party/' + rel)
            if entry.file_size > 32 * 1024 * 1024:
                raise ValueError('模型大小异常')
            data = bundle.read(entry)
            if hashlib.sha256(data).hexdigest() != digest:
                raise ValueError('模型校验失败 ' + rel)
            if not path.exists():
                pending.append((path, data))
            elif path.read_bytes() != data:
                raise ValueError('目标已存在且内容不同 ' + rel)
    for path, data in pending:
        with path.open('xb') as output:
            output.write(data)
    print('已核对 3 个模型，新增', len(pending))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    install(parser.parse_args().archive)

