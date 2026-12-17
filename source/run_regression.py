"""Run all offline regressions, disposing old Tk interpreters on the main thread.

The suite deliberately alternates real Tk windows with background queue tests.
CPython may otherwise collect a destroyed Tk interpreter in the next worker,
which Windows Tcl forbids. Collect between cases before a new worker starts.
"""
import gc,sys,threading,unittest,types
from pathlib import Path

class MainThreadResult(unittest.TextTestResult):
    previous_used_tk=False
    def startTest(self,test):
        if threading.current_thread() is not threading.main_thread():raise RuntimeError('Regression runner requires the main thread')
        module=sys.modules[test.__class__.__module__]
        uses_tk=any((isinstance(value,types.ModuleType) and value.__name__.startswith('tkinter')) or (isinstance(value,type) and value.__module__.startswith('tkinter')) for value in vars(module).values())
        # Some integration tests construct Tk through imported fixtures rather
        # than a module-level tkinter name. Dispose the previous case before
        # any following queue/ONNX worker can trigger cyclic collection.
        gc.collect()
        self.previous_used_tk=uses_tk
        super().startTest(test)

if __name__=='__main__':
    suite=unittest.defaultTestLoader.discover(str(Path(__file__).parent/'tests'))
    result=unittest.TextTestRunner(verbosity=2 if '-v' in sys.argv else 1,resultclass=MainThreadResult).run(suite)
    raise SystemExit(0 if result.wasSuccessful() and not result.skipped else 1)
