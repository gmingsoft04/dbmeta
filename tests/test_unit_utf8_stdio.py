"""dbmeta._utf8 单元测试 — 统一 UTF-8 标准流输出。"""

from __future__ import annotations

import pytest

from dbmeta._utf8 import use_utf8_stdio

pytestmark = pytest.mark.unit


class _FakeStream:
    """记录 reconfigure 调用的假流。"""

    def __init__(self, boom: bool = False):
        self.calls: list[dict] = []
        self.encoding = "cp936"
        self._boom = boom

    def reconfigure(self, **kw):
        if self._boom:
            raise OSError("no console")
        self.calls.append(kw)
        self.encoding = kw.get("encoding", self.encoding)


class _NoReconfigure:
    """没有 reconfigure 方法的流 (如 io.StringIO)。"""


class TestUseUtf8Stdio:
    def test_reconfigures_each_stream_to_utf8(self):
        a, b = _FakeStream(), _FakeStream()

        use_utf8_stdio((a, b))

        expected = [{"encoding": "utf-8", "errors": "replace"}]
        assert a.calls == expected
        assert b.calls == expected
        assert a.encoding == "utf-8"

    def test_skips_stream_without_reconfigure(self):
        stream = _FakeStream()

        use_utf8_stdio((_NoReconfigure(), stream))

        assert stream.calls == [{"encoding": "utf-8", "errors": "replace"}]

    def test_swallows_reconfigure_failure(self):
        use_utf8_stdio((_FakeStream(boom=True),))  # 不应抛异常

    def test_default_streams_and_idempotent(self):
        use_utf8_stdio()
        use_utf8_stdio()  # 第二次应为空操作
