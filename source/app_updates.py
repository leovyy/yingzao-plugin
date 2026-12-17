"""Compatibility entry point for the plugin-only GitHub updater."""
from plugin_updater import operate,status

def start(app,action):return operate(app,'install' if action=='download' else action)
def queue_install(app):return operate(app,'install')
def open_releases():
    import webbrowser
    return dict(open_requested=webbrowser.open('https://github.com/leovyy/yingzao-plugin/releases'))
