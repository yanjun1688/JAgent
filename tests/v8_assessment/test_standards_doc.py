"""判定标准文档：CRUD 与「有文档才算有标准」。"""

from __future__ import annotations

from pathlib import Path

import pytest

from jagent.standards_doc import (
    StandardsDocError,
    delete_doc,
    documents_text,
    get_doc,
    list_docs,
    save_doc,
)


def test_save_get_list_delete(tmp_path: Path) -> None:
    saved = save_doc(tmp_path, "orders", "# 订单\n\n支付后状态必须是 PAID。\n")

    assert saved["name"] == "orders"
    assert saved["title"] == "订单"
    assert get_doc(tmp_path, "orders")["content"].startswith("# 订单")
    assert [row["name"] for row in list_docs(tmp_path)] == ["orders"]

    delete_doc(tmp_path, "orders")
    assert list_docs(tmp_path) == []
    with pytest.raises(StandardsDocError):
        get_doc(tmp_path, "orders")


def test_name_and_size_are_validated(tmp_path: Path) -> None:
    with pytest.raises(StandardsDocError):
        save_doc(tmp_path, "Bad Name", "x")
    with pytest.raises(StandardsDocError):
        save_doc(tmp_path, "ok", "x" * 50_001)


def test_documents_text_is_bounded_and_named(tmp_path: Path) -> None:
    save_doc(tmp_path, "a_doc", "# A\n期望 A")
    save_doc(tmp_path, "b_doc", "# B\n期望 B")

    text = documents_text(tmp_path)

    assert "文档：a_doc" in text and "文档：b_doc" in text
    assert "期望 A" in text and "期望 B" in text
