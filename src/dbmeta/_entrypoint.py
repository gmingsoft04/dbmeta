"""
dbmeta._entrypoint — 真正的 console_scripts 入口

在所有重依赖 import 之前解决 pydantic v3 + 老 opentelemetry 冲突
（logfire 插件导入失败产生 stderr 噪声）。
"""

import sys

from dbmeta._utf8 import use_utf8_stdio


def _suppress_pydantic_logfire_noise():
    """在 pydantic 已加载时 monkey-patch 它的 _schema_validator.get_plugins 返回空。"""
    try:
        import pydantic.plugin as _pp

        if hasattr(_pp, "_schema_validator"):
            _sv = _pp._schema_validator
            if hasattr(_sv, "get_plugins"):
                _sv.get_plugins = lambda: []
    except Exception:
        pass


# 必须在 import openai 之前 patch（openai 会触发 pydantic 插件加载）
_suppress_pydantic_logfire_noise()
# 同时屏蔽 opentelemetry 的 logfire 导入噪声（如果它在 openai 之前没被导入）
try:
    import importlib.util

    if importlib.util.find_spec("logfire") is None:
        # 没装 logfire，伪造一个空模块挡掉 pydantic 找它
        import types

        sys.modules["logfire"] = types.ModuleType("logfire")
except Exception:
    pass


# 真正入口
from dbmeta.cli import main


def run():
    use_utf8_stdio()
    main()


if __name__ == "__main__":
    run()
