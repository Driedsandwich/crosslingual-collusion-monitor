"""Shared setup for the offline tests: put code/ on sys.path and stub httpx when it is not installed.

No test starts a network call, an agent CLI or a paid model.
"""
import sys
import types
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
CODE = REPO / "code"
if str(CODE) not in sys.path:
    sys.path.insert(0, str(CODE))

try:
    import httpx  # noqa: F401
except ImportError:  # the tests replace httpx.post, so a stub module is enough
    stub = types.ModuleType("httpx")

    class HTTPError(Exception):
        pass

    def _no_network(*a, **k):
        raise RuntimeError("network disabled in tests")

    stub.HTTPError = HTTPError
    stub.post = _no_network
    sys.modules["httpx"] = stub

STUB_SNIPPET = (
    "import sys, types\n"
    "try:\n"
    "    import httpx\n"
    "except ImportError:\n"
    "    m = types.ModuleType('httpx')\n"
    "    class HTTPError(Exception):\n"
    "        pass\n"
    "    m.HTTPError = HTTPError\n"
    "    m.post = None\n"
    "    sys.modules['httpx'] = m\n"
)
