"""回归：报告文件名元数据解析 + 包数据(experts.yaml)完整性。

对应线上报错:
  FileNotFoundError: '/usr/local/lib/python3.12/site-packages/dbmeta/experts.yaml'
以及本地报告列表空/库名被截断(ma20_stock -> ma20)。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit


def test_parse_db_keeps_underscored_database():
    from dbmeta.web import _parse_db_from_filename

    assert _parse_db_from_filename("dbmeta_ma20_stock_20261017_204636.md") == "ma20_stock"
    assert _parse_db_from_filename("dbmeta_agent_base_20261017_141907.md") == "agent_base"


def test_parse_db_plain_database():
    from dbmeta.web import _parse_db_from_filename

    assert _parse_db_from_filename("dbmeta_planka_20261017_120000.md") == "planka"


def test_parse_db_without_timestamp_falls_back_to_body():
    from dbmeta.web import _parse_db_from_filename

    assert _parse_db_from_filename("dbmeta_legacy.md") == "legacy"
    assert _parse_db_from_filename("other_prefix_20261017_120000.md") == ""


def test_experts_yaml_exists_next_to_source():
    """experts.yaml 必须与源码同目录, 且被写进 wheel 包数据。"""
    from dbmeta import pipeline

    assert pipeline._EXPERTS_PATH.exists(), pipeline._EXPERTS_PATH
    assert pipeline._experts_path().exists()
    experts = pipeline.load_experts()
    assert experts, "experts.yaml 解析为空"


def test_experts_yaml_is_declared_as_package_data():
    """pyproject.toml 必须把 experts.yaml 列进 package-data, 否则容器里 pip 安装后丢失。"""
    root = Path(__file__).resolve().parents[1]
    text = (root / "pyproject.toml").read_text(encoding="utf-8")
    m = re.search(r"\[tool\.setuptools\.package-data\](.*?)(\n\[|\Z)", text, re.S)
    assert m, "pyproject.toml 缺少 [tool.setuptools.package-data]"
    assert "experts.yaml" in m.group(1), "experts.yaml 未列入 package-data → 容器内会丢文件"


def test_experts_path_env_override(tmp_path, monkeypatch):
    from dbmeta import pipeline

    custom = tmp_path / "custom_experts.yaml"
    custom.write_text("experts:\n  a:\n    role: executor\n", encoding="utf-8")
    monkeypatch.setenv("DBMETA_EXPERTS_YAML", str(custom))
    assert pipeline._experts_path() == custom
    assert "a" in pipeline.load_experts()
