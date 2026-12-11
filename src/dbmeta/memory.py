"""
dbmeta.memory — 跨会话语义检索记忆

- 写入: 对话成功后 LLM 提取事实 (chat.extract_memories) -> 可选向量化 (ollama embed) -> 落库
- 检索: 问题向量化 + 关键词命中的混合评分, 取 top-N 注入 system prompt

向量化依赖本机/容器内 ollama 的 embedding 模型 (默认 qwen3-embedding:0.6b);
不可用时自动退化为纯关键词检索, 不影响主流程。
"""

from __future__ import annotations

import json
import math
import os
import re
import urllib.request

from dbmeta import chatstore

_EMBED_MODEL = os.environ.get("OLLAMA_EMBED_MODEL", "qwen3-embedding:0.6b")
_EMBED_TIMEOUT = 10
_RETRIEVE_LIMIT = 8


def _ollama_base() -> str:
    """原生 API 基址 (环境变量里的 OpenAI 兼容地址去掉 /v1)。"""
    base = (os.environ.get("OLLAMA_BASE_URL") or "").rstrip("/")
    if base.endswith("/v1"):
        base = base[:-3]
    return base


def embed_texts(texts: list[str]) -> list[list[float]] | None:
    """批量向量化; ollama 不可用/失败返回 None (调用方退化关键词检索)。"""
    base = _ollama_base()
    if not base:
        return None
    try:
        req = urllib.request.Request(
            base + "/api/embed",
            data=json.dumps({"model": _EMBED_MODEL, "input": texts}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=_EMBED_TIMEOUT) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        embs = data.get("embeddings")
        return embs if isinstance(embs, list) else None
    except Exception:
        return None


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if not na or not nb:
        return 0.0
    return dot / (na * nb)


def _terms(text: str) -> list[str]:
    """提问分词: 英数词 (>=2) + 连续中文片段。"""
    return [t for t in re.findall(r"[A-Za-z0-9_]{2,}|[\u4e00-\u9fff]{2,}", text or "")]


def retrieve_memories(
    question: str,
    conn_id: str | None = None,
    database: str | None = None,
    limit: int = _RETRIEVE_LIMIT,
) -> list[str]:
    """混合检索: 关键词命中 + 向量余弦 (可用时), 返回按相关度排序的事实文本。"""
    q_emb = None
    if _ollama_base():
        q_emb = embed_texts([question])
    rows = chatstore.search_memories(
        terms=_terms(question),
        query_embedding=(q_emb[0] if q_emb else None),
        conn_id=conn_id,
        database=database,
        limit=limit,
    )
    return [r["content"] for r in rows]


def remember(
    question: str,
    answer: str,
    conn_id: str | None = None,
    database: str | None = None,
    session_id: str | None = None,
    provider: str = "auto",
) -> int:
    """从一问一答提取事实 -> 向量化 -> 落库。返回写入条数 (失败静默 0)。"""
    from dbmeta.chat import extract_memories

    try:
        facts = extract_memories(question, answer, provider=provider)
    except Exception:
        return 0
    if not facts:
        return 0
    embs = embed_texts(facts) if _ollama_base() else None
    if embs and len(embs) != len(facts):
        embs = None
    return chatstore.add_memories(
        conn_id, facts, database=database, source_session=session_id, embeddings=embs
    )
