"""File-picker defaults shared by local tools, without settings or file writes."""
import os
from pathlib import Path
import re
import sys

_ID = re.compile(r'[a-f0-9]{32}\Z')


def existing_directory(value):
    """Return an existing directory as a string, or an empty native-dialog default."""
    if not isinstance(value, (str, os.PathLike)):
        return ''
    try:
        path = Path(value).expanduser().resolve()
        return str(path) if path.is_dir() else ''
    except (OSError, ValueError, TypeError):
        return ''


def generated_image_directory(controller):
    """Current task folder, newest actual generated result, then the data root.

    Only names and file modification times are inspected. No task JSON,
    credentials, image pixels, or API settings are read, and no folder is made.
    """
    active = existing_directory(getattr(controller, 'active_image_directory', None))
    if active:return active
    robot = getattr(controller, 'robot', None)
    root = existing_directory(getattr(robot, 'root', None))
    if not root:
        root = existing_directory(getattr(controller, 'data_root', None))
    if not root:
        app = Path(sys.executable).resolve().parent if getattr(sys, 'frozen', False) else Path(__file__).resolve().parent
        root = existing_directory(app / 'data')
    if not root:
        return ''
    task = getattr(controller, 'task', None)
    task_id = task.get('id') if isinstance(task, dict) else None
    if isinstance(task_id, str) and _ID.fullmatch(task_id):
        current = existing_directory(Path(root) / task_id)
        if current:
            return current
    newest = None
    newest_time = -1
    try:
        for folder in Path(root).iterdir():
            if not _ID.fullmatch(folder.name) or not folder.is_dir():
                continue
            try:
                for image in folder.iterdir():
                    # Reference inputs and generation-preview.png are not
                    # completed generated results, and must not change defaults.
                    if image.suffix.lower() != '.png' or not _ID.fullmatch(image.stem) or not image.is_file():
                        continue
                    modified = image.stat().st_mtime_ns
                    if modified > newest_time:
                        newest, newest_time = folder, modified
            except OSError:
                continue
    except OSError:
        pass
    return str(newest) if newest is not None else root


def save_dialog_directory(controller, source=None):
    """Prefer the source image's folder; fall back to generated image location."""
    if isinstance(source, (str, os.PathLike)):
        try:
            path = Path(source).expanduser()
            if path.is_file():
                parent = existing_directory(path.parent)
                if parent:
                    return parent
        except (OSError, ValueError, TypeError):
            pass
    return generated_image_directory(controller)
