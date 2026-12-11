---
name: Pull Request
description: 提交代码变更
labels: ""
body:
  - type: textarea
    id: motivation
    attributes:
      label: 动机
      description: 为什么需要这个改动？解决了什么问题？（PR 最重要的部分）
    validations:
      required: true

  - type: textarea
    id: changes
    attributes:
      label: 变更内容
    validations:
      required: true

  - type: checkboxes
    id: checks
    attributes:
      label: 提交前确认
      options:
        - label: ruff check . 与 ruff format --check . 均通过
        - label: python -m pytest -m unit -q 全绿
        - label: 新逻辑已补单测（LLM/DB 相关用 monkeypatch 打桩）
        - label: 已在 CHANGELOG 的 [未发布] 段落加条目
        - label: 若改了前端，已执行 npm run build 验证
        - label: 未引入密钥/主机/账号等硬编码
