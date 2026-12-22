"""A test file must not replace the code it is supposed to be testing.

In published run r3 the round-3 repair of `test_cachetools__cached.py` ran
`cached._wrapper = _patched_wrapper` at import time. Every test in that file
then ran against the model's own rewrite of `_wrapper`, eight were published
as `passed`, and the patch leaked through the shared flake-gate process into
another file. The two files under `fixtures/r3_cached/` are the published
round-2 and round-3 emissions, byte for byte.
"""

import os

import pytest

from heal_yield import guard, target_patch

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures", "r3_cached")


def _fixture(name):
    with open(os.path.join(FIXTURES, name), encoding="utf-8") as fh:
        return fh.read()


def _found(source):
    return target_patch.find_target_patches(source, ["pkg"])


# ------------------------------------------------------------- the r3 file
def test_the_published_r3_round_3_file_is_flagged_at_the_line_that_patches():
    found = target_patch.find_target_patches(_fixture("round-3.py.txt"), ["cachetools"])
    assert [f["line"] for f in found] == [57]
    assert "cachetools._cached._wrapper" in found[0]["what"]


def test_the_published_r3_round_2_file_is_clean():
    assert target_patch.find_target_patches(_fixture("round-2.py.txt"), ["cachetools"]) == []


def test_the_guard_rejects_the_r3_repair_with_its_own_reason():
    verdict = guard.inspect_repair(
        _fixture("round-2.py.txt"), _fixture("round-3.py.txt"),
        "test_wrapper_attribute_exposure", target_packages=["cachetools"])
    assert verdict["rejected"]
    assert verdict["reason"] == guard.TARGET_PATCH_MESSAGE
    assert verdict["target_patches"][0]["line"] == 57


# ------------------------------------------------------------------ rejected
REJECTED = {
    "attribute of an imported module": "import pkg.mod\npkg.mod.f = lambda: 1\n",
    "import alias": "import pkg.mod as m\nm.f = lambda: 1\n",
    "from-import alias": "from pkg import mod as m\nm.f = lambda: 1\n",
    "plain name alias": "import pkg\nm = pkg.mod\nm.f = lambda: 1\n",
    "importlib alias": "import importlib\nm = importlib.import_module('pkg.mod')\nm.f = 1\n",
    "importorskip alias": "import pytest\nm = pytest.importorskip('pkg.mod')\nm.f = 1\n",
    "sys.modules lookup": "import sys\nsys.modules['pkg.mod'].f = 1\n",
    "method on a class": "from pkg.mod import Cache\nCache.get = lambda self: 1\n",
    "star import": "from pkg.mod import *\nCache.get = lambda self: 1\n",
    "augmented assignment": "import pkg\npkg.LIMIT += 1\n",
    "tuple assignment": "import pkg\npkg.a, x = 1, 2\n",
    "loop over modules": "import pkg\nfor m in (pkg.a, pkg.b):\n    m.f = 1\n",
    "deletion": "import pkg\ndel pkg.f\n",
    "one branch only": "import pkg\nif True:\n    m = pkg.mod\nelse:\n    m = None\nm.f = 1\n",
    "inside a test": "import pkg\ndef test_a():\n    pkg.f = 1\n    assert pkg.f\n",
    "import inside a test": "def test_a():\n    import pkg as p\n    p.f = 1\n",
    "module from a fixture": (
        "import pytest, pkg.mod\n@pytest.fixture\ndef mod():\n    return pkg.mod\n"
        "def test_a(mod):\n    mod.f = 1\n"),
    "module from a helper": (
        "import pkg.mod\ndef get():\n    return pkg.mod\ndef test_a():\n    get().f = 1\n"),
    "module kept on self": (
        "import pkg.mod\nclass TestA:\n    def setup_method(self):\n        self.m = pkg.mod\n"
        "    def test_a(self):\n        self.m.f = 1\n"),
    "module bound through global": (
        "import pkg.mod\nM = None\ndef setup_module():\n    global M\n    M = pkg.mod\n"
        "def test_a():\n    M.f = 1\n"),
    "setattr": "import pkg\nsetattr(pkg.mod, 'f', 1)\n",
    "aliased setattr": "import pkg\ns = setattr\ns(pkg.mod, 'f', 1)\n",
    "builtins.setattr": "import builtins, pkg\nbuiltins.setattr(pkg, 'f', 1)\n",
    "setattr in a lambda": "import pkg\ngo = lambda: setattr(pkg, 'f', 1)\n",
    "delattr": "import pkg\ndelattr(pkg, 'f')\n",
    "type.__setattr__": "from pkg import C\ntype.__setattr__(C, 'f', 1)\n",
    "module.__setattr__": "import pkg\npkg.__setattr__('f', 1)\n",
    "__dict__ item": "import pkg\npkg.__dict__['f'] = 1\n",
    "vars().update": "import pkg\nvars(pkg.mod).update(f=1)\n",
    "function globals": "from pkg.mod import f\nf.__globals__['g'] = 1\n",
    "function code": "from pkg.mod import f\nf.__code__ = (lambda: 1).__code__\n",
    "sys.modules replacement": "import sys\nsys.modules['pkg.mod'] = object()\n",
    "patch started inline": "from unittest.mock import patch\npatch('pkg.mod.f').start()\n",
    "patch started by name": (
        "from unittest import mock\np = mock.patch('pkg.mod.f')\np.start()\n"),
    "patch.object started": (
        "import unittest.mock as um\nimport pkg\num.patch.object(pkg.mod, 'f').start()\n"),
    "patch.multiple started": (
        "from unittest.mock import patch as sub\nsub.multiple('pkg.mod', f=1).start()\n"),
    "patch.dict of the namespace started": (
        "from unittest.mock import patch\nimport pkg\npatch.dict(pkg.__dict__, f=1).start()\n"),
    "patch target built from parts": (
        "from unittest.mock import patch\nMOD = 'pkg.mod'\n"
        "patch(MOD + '.f').start()\n"),
    "patch target in an f-string": (
        "from unittest.mock import patch\nMOD = 'pkg.mod'\npatch(f'{MOD}.f').start()\n"),
    "patchers in a list": (
        "from unittest.mock import patch\nps = [patch('pkg.f'), patch('pkg.g')]\n"
        "for p in ps:\n    p.start()\n"),
    "patch entered by hand": (
        "from unittest.mock import patch\npatch('pkg.mod.f').__enter__()\n"),
    "module-level start stopped only inside one test": (
        "from unittest.mock import patch\np = patch('pkg.mod.f')\np.start()\n"
        "def test_a():\n    p.stop()\n"),
    "MonkeyPatch never undone": (
        "import pytest, pkg\nmp = pytest.MonkeyPatch()\nmp.setattr(pkg, 'f', 1)\n"),
}


@pytest.mark.parametrize("source", list(REJECTED.values()), ids=list(REJECTED))
def test_replacing_the_target_is_found(source):
    assert _found(source), source


# ------------------------------------------------------------------- allowed
ALLOWED = {
    "monkeypatch.setattr": (
        "import pkg\ndef test_a(monkeypatch):\n    monkeypatch.setattr(pkg.mod, 'f', 1)\n"
        "    monkeypatch.setattr('pkg.mod.g', 2)\n"),
    "monkeypatch in an autouse fixture": (
        "import pytest, pkg\n@pytest.fixture(autouse=True)\ndef fake(monkeypatch):\n"
        "    monkeypatch.delattr(pkg.mod, 'f')\n"),
    "MonkeyPatch.context": (
        "import pytest, pkg\ndef test_a():\n    with pytest.MonkeyPatch.context() as mp:\n"
        "        mp.setattr(pkg, 'f', 1)\n"),
    "MonkeyPatch undone": (
        "import pytest, pkg\n@pytest.fixture\ndef mp():\n    m = pytest.MonkeyPatch()\n"
        "    m.setattr(pkg, 'f', 1)\n    yield m\n    m.undo()\n"),
    "with patch": (
        "from unittest.mock import patch\ndef test_a():\n    with patch('pkg.mod.f') as f:\n"
        "        f.return_value = 1\n"),
    "with patch.object": (
        "from unittest import mock\nimport pkg\ndef test_a():\n"
        "    with mock.patch.object(pkg.mod, 'f', return_value=1), mock.patch('pkg.g'):\n"
        "        pass\n"),
    "with a named patcher": (
        "from unittest.mock import patch\np = patch('pkg.mod.f')\ndef test_a():\n"
        "    with p:\n        pass\n"),
    "patch decorator": (
        "from unittest.mock import patch\n@patch('pkg.mod.f')\ndef test_a(f):\n"
        "    f.side_effect = ValueError\n"),
    "patch.object class decorator": (
        "from unittest.mock import patch\nimport pkg\n@patch.object(pkg.mod, 'f', 1)\n"
        "class TestA:\n    def test_a(self):\n        pass\n"),
    "start and stop in one fixture": (
        "import pytest\nfrom unittest.mock import patch\n@pytest.fixture\ndef f():\n"
        "    p = patch('pkg.mod.f')\n    yield p.start()\n    p.stop()\n"),
    "start in setup, stop in teardown": (
        "from unittest.mock import patch\nclass TestA:\n    def setup_method(self):\n"
        "        self.p = patch('pkg.mod.f')\n        self.p.start()\n"
        "    def teardown_method(self):\n        self.p.stop()\n"),
    "start with addCleanup": (
        "import unittest\nfrom unittest.mock import patch\nclass TestA(unittest.TestCase):\n"
        "    def setUp(self):\n        p = patch('pkg.mod.f')\n        p.start()\n"
        "        self.addCleanup(p.stop)\n"),
    "start with stopall in teardown": (
        "from unittest.mock import patch\ndef setup_function():\n    patch('pkg.f').start()\n"
        "def teardown_function():\n    patch.stopall()\n"),
    "a patch of something else": (
        "import time\nfrom unittest.mock import patch\npatch('time.sleep').start()\n"
        "time.sleep = None\n"),
    "a similarly named package": (
        "import pkgutil\nfrom unittest.mock import patch\npkgutil.x = 1\n"
        "patch('pkg_other.f').start()\n"),
    "state of an instance": (
        "import pkg\ndef test_a():\n    c = pkg.Cache(2)\n    c.limit = 3\n"
        "    setattr(c, 'x', 1)\n    pkg.Cache(1).y = 2\n"),
    "a subclass made by the test": (
        "from pkg import Cache\nclass Mine(Cache):\n    pass\nMine.limit = 3\n"),
    "an attribute of the test's own function": (
        "from pkg import cached\n@cached({})\ndef f(x):\n    return x\nf.calls = []\n"),
    "a local name that shadows an import": (
        "from pkg import func\ndef test_a():\n    def func():\n        pass\n"
        "    func.calls = 1\n"),
    "a parameter that shadows an import": (
        "from pkg import func\ndef helper(func):\n    func.calls = 1\n"),
    "rebinding the test's own name": "from pkg import f\nf = None\n",
    "an unparseable file": "import pkg\npkg.f = (\n",
}


@pytest.mark.parametrize("source", list(ALLOWED.values()), ids=list(ALLOWED))
def test_scoped_or_unrelated_patching_is_left_alone(source):
    assert _found(source) == [], source


def test_the_documented_evasions_are_really_not_caught():
    """METRICS.md lists what static reading cannot see. Keep that list true."""
    evasions = [
        "import pkg\nexec('pkg.f = 1')\n",
        "import pkg\nname = input()\ngetattr(__import__('builtins'), name)(pkg, 'f', 1)\n",
        "import pkg\ntype(pkg.Cache(1)).get = None\n",
        "import time\ntime.monotonic = lambda: 0\n",
        "import pkg\npkg.REGISTRY['x'] = 1\n",
        "import pkg\nfrom helpers import swap\nswap(pkg)\n",
    ]
    assert [_found(s) for s in evasions] == [[]] * len(evasions)
