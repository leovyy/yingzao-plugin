"""Prepare a complete first frame before revealing a restored Tk window."""
import sys
import tkinter as tk

def configure_painting(window):
    """Keep Tk collection on the UI thread; don't alter layered window styles."""
    from tk_lifecycle import ensure_ui_gc_guard
    ensure_ui_gc_guard(window._root())

def commit_frame(window):
    """Synchronously repaint children after restoring the visible alpha."""
    if sys.platform!='win32':return
    import ctypes
    from ctypes import wintypes
    user=ctypes.WinDLL('user32',use_last_error=True)
    user.GetAncestor.argtypes=(wintypes.HWND,wintypes.UINT);user.GetAncestor.restype=wintypes.HWND
    user.RedrawWindow.argtypes=(wintypes.HWND,ctypes.c_void_p,wintypes.HANDLE,wintypes.UINT);user.RedrawWindow.restype=wintypes.BOOL
    hwnd=user.GetAncestor(window.winfo_id(),2)
    if hwnd:user.RedrawWindow(hwnd,None,None,0x585)

def native_redraw(window):
    if sys.platform!='win32':return
    import ctypes
    from ctypes import wintypes
    user=ctypes.WinDLL('user32',use_last_error=True)
    user.GetAncestor.argtypes=(wintypes.HWND,wintypes.UINT);user.GetAncestor.restype=wintypes.HWND
    user.RedrawWindow.argtypes=(wintypes.HWND,ctypes.c_void_p,wintypes.HANDLE,wintypes.UINT);user.RedrawWindow.restype=wintypes.BOOL
    hwnd=user.GetAncestor(window.winfo_id(),2)
    if hwnd:user.RedrawWindow(hwnd,None,None,0x185) # INVALIDATE|ERASE|ALLCHILDREN|UPDATENOW

def present(window,prepare):
    hidden=window.state() in ('withdrawn','iconic')
    configure_painting(window)
    opacity=None
    if hidden:
        opacity=window.attributes('-alpha');window.attributes('-alpha',0)
    try:
        window.deiconify();window.update_idletasks()
        prepare();window.update_idletasks()
        if hidden:native_redraw(window)
    finally:
        if opacity is not None and window.winfo_exists():window.attributes('-alpha',opacity)
    if hidden:commit_frame(window)
    window.lift();window.focus_force()
