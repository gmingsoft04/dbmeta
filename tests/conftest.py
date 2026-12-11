"""conftest for dbmeta: 自动加载 .env 让集成测试读到密码"""

import os
from pathlib import Path

# 找 .env（项目根）
_ENV_CANDIDATES = [
    Path(__file__).parent.parent / ".env",
    Path(__file__).parent.parent / ".env.example",
]

for _p in _ENV_CANDIDATES:
    if _p.exists():
        try:
            for _line in _p.read_text(encoding="utf-8").splitlines():
                _line = _line.strip()
                if not _line or _line.startswith("#") or "=" not in _line:
                    continue
                _k, _v = _line.split("=", 1)
                os.environ.setdefault(_k.strip(), _v.strip())
        except Exception:
            pass
        break
