"""dbmeta — AI-powered MySQL database health check.

3 分钟接入，3 个专家 (容量/新鲜度/结构) 并行分析 + 主编汇总。
"""

__version__ = "0.13.2"


# 屏蔽 pydantic logfire 插件（opentelemetry 缺常量会打 ImportError 噪声到 stderr）
# 这是 Windows + Python 3.14 + 老 opentelemetry 组合的已知干扰，非 dbmeta 问题
try:
    import pydantic.plugin as _pp

    if hasattr(_pp, "_schema_validator"):
        _sv = _pp._schema_validator
        if hasattr(_sv, "get_plugins"):
            _sv.get_plugins = lambda: []  # 静默坏插件
except Exception:
    pass
