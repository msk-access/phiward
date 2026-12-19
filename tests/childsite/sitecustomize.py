"""Test-only (never shipped): Python imports this at start in each child process a test starts
(conftest puts this folder first on the child's PYTHONPATH). The account's home folder in the
password database becomes the child's $HOME, as conftest makes it in the test process, so a
child (doctor, setup, launch) never reads the operator's real home folder. A child that skips
PYTHONPATH (`-I`, `-E`) or this file (`-S`) keeps the real lookup."""

import os
import pwd
import sys


def _made_up_home():
    home = os.environ.get("HOME")
    if not home:
        return
    real = pwd.getpwuid

    def getpwuid(uid):
        entry = real(uid)
        if uid != os.getuid():
            return entry
        fields = list(entry)
        fields[5] = home  # pw_dir
        return pwd.struct_passwd(fields)
    pwd.getpwuid = getpwuid


def _pin_locks_in_home():
    """phiward's pin lock (`pin.LOCK_ROOT`, /tmp) goes under the child's made-up $HOME, as
    conftest puts it under the run's folder in the test process."""
    home = os.environ.get("HOME")
    if not home or not os.path.isdir(home):
        return
    import importlib.util

    class Finder:
        def find_spec(self, name, path=None, target=None):
            if name != "phiward.pin":
                return None
            sys.meta_path.remove(self)
            try:
                spec = importlib.util.find_spec(name)
            finally:
                sys.meta_path.insert(0, self)
            if spec is None or spec.loader is None:
                return spec
            run = spec.loader.exec_module

            def exec_module(module):
                run(module)
                module.LOCK_ROOT = home
            spec.loader.exec_module = exec_module
            return spec
    sys.meta_path.insert(0, Finder())


def _the_one_this_hides():
    """The interpreter's own sitecustomize (Homebrew and Debian ship one), which this file
    hides by coming first on the path."""
    import importlib.machinery
    import importlib.util
    here = os.path.dirname(os.path.abspath(__file__))
    rest = [p for p in sys.path if os.path.abspath(p or ".") != here]
    spec = importlib.machinery.PathFinder.find_spec("sitecustomize", rest)
    if spec is not None and spec.loader is not None:
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)


_made_up_home()
_pin_locks_in_home()
_the_one_this_hides()
