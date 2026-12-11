"""dbmeta.__main__ — 允许 python -m dbmeta 调用

放在最前的"死插件"屏蔽：pydantic v3 试图加载 logfire 插件，
而 Windows + 老 opentelemetry 缺 _ON_EMIT_RECURSION_COUNT_KEY 常量，
会导致 pydantic 每次启动都向 stderr 打 ImportError 噪声。
dbmeta 不依赖 pydantic 的插件能力，直接 monkey-patch 关掉。
"""

import sys


def _suppress_pydantic_logfire_noise():
    if "pydantic" in sys.modules:
        return
    try:
        import pydantic.plugin as _pp

        if hasattr(_pp, "_schema_validator"):
            _sv = _pp._schema_validator
            if hasattr(_sv, "get_plugins"):
                _sv.get_plugins = lambda: []
    except Exception:
        pass


_suppress_pydantic_logfire_noise()
from dbmeta.cli import main  # noqa: E402  (必须在 monkey-patch 之后)

if __name__ == "__main__":
    main()
