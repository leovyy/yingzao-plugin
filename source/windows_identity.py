"""Explicit Windows application identity for source and packaged native windows."""
import os
from pathlib import Path

APP_ID='Yingzao.Xiaoying.Desktop'

def desktop_dpi_scale():
    """Draw the Tk desktop at system DPI instead of stretching a 96-DPI bitmap."""
    if os.name!='nt':return 1.
    import ctypes
    user=ctypes.windll.user32
    try:
        set_context=user.SetProcessDpiAwarenessContext
        set_context.argtypes=[ctypes.c_void_p]
        set_context(ctypes.c_void_p(-2))  # System DPI awareness, before creating Tk.
        return max(1.,user.GetDpiForSystem()/96)
    except AttributeError:
        return 1.

def prepare():
    if os.name!='nt':return dict(app_id=APP_ID,applied=False)
    import ctypes
    result=ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    return dict(app_id=APP_ID,applied=result==0,hresult=result)

def apply(window):
    from tools_visuals import APP_ICON,APP_MARK
    from PIL import Image,ImageTk
    if APP_ICON.is_file():window.iconbitmap(str(APP_ICON))
    if APP_MARK.is_file():
        with Image.open(APP_MARK) as image:photo=ImageTk.PhotoImage(image.convert('RGBA'),master=window)
        window.iconphoto(True,photo);window._xiaoying_icon_photo=photo
    return dict(icon=str(APP_ICON),icon_exists=APP_ICON.is_file())
