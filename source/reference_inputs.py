"""Attach bounded extra PNG references to a reviewed, unsubmitted task."""
import hashlib
import uuid
from pathlib import Path


def attach_extra_references(robot, task, paths):
    from image_input import read_png
    if task['status'] != 'planned' or task.get('calls') or task.get('artifacts'):
        raise ValueError('只能为尚未提交的计划添加初始参考图。')
    values = list(paths)
    if len(values) > 4:
        raise ValueError('最多使用底图和 4 张附加参考图。')
    if values and not task['spec'].get('has_reference'):
        raise ValueError('请先指定第一张参考图。')
    data = [read_png(Path(path)) for path in values]
    names = []
    for index, picture in enumerate(data):
        name = 'revision-reference-' + uuid.uuid4().hex + '-' + str(index) + '.png'
        (robot.path(task['id']) / name).write_bytes(picture)
        names.append(name)
    task['initial_reference_files'] = names
    task['initial_reference_sha256'] = [hashlib.sha256(picture).hexdigest() for picture in data]
    robot.save(task)
    return task
