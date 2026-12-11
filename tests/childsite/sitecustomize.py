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
_the_one_this_hides()
