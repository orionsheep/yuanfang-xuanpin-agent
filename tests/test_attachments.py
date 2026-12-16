"""附件：检查上传、存盘、按段读，以及不能读到上传目录以外的文件。不联网。"""

import base64
import io

import pytest
from openpyxl import Workbook

from xuanpin.events import Normalizer
from xuanpin.tools.attachments import AttachmentError, agent_note, clean_name, parse_upload, read_attachment, save_uploads


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def test_clean_name():
    assert clean_name("../../etc/passwd") == "passwd"
    assert clean_name("C:\\Users\\me\\销售.xlsx") == "销售.xlsx"
    assert clean_name(".env") == "env"
    assert clean_name("a\x00b.csv") == "ab.csv"


def test_parse_upload_rules():
    assert parse_upload(None) == []
    ok = parse_upload([{"name": "销售.csv", "base64": b64("品名,销量\n草莓,12\n".encode())}])
    assert ok[0][0] == "销售.csv" and b"12" in ok[0][1]
    with pytest.raises(AttachmentError, match="另存为 PDF"):
        parse_upload([{"name": "报价.docx", "base64": b64(b"x")}])
    with pytest.raises(AttachmentError, match="看不了图片"):
        parse_upload([{"name": "截图.png", "base64": b64(b"x")}])
    with pytest.raises(AttachmentError, match="最多"):
        parse_upload([{"name": f"{i}.txt", "base64": b64(b"x")} for i in range(6)])
    with pytest.raises(AttachmentError, match="base64"):
        parse_upload([{"name": "a.txt", "base64": "不是base64"}])


def _xlsx() -> bytes:
    book = Workbook()
    sheet = book.active
    sheet.title = "12月销售"
    sheet.append(["品名", "产区", "销量", "单价"])
    sheet.append(["丹东 99 草莓", "辽宁东港", 120, 89.0])
    sheet.append(["红美人", "浙江象山", 80, 128.5])
    buf = io.BytesIO()
    book.save(buf)
    return buf.getvalue()


def test_read_saved_files(tmp_path):
    folder = tmp_path / "uploads" / "s1"
    saved = save_uploads([("销售.xlsx", _xlsx()), ("供应商.csv", "供应商,电话\n东港合作社,123\n".encode("gb18030"))], folder)
    assert [f["kind"] for f in saved] == ["Excel", "表格"]
    note = agent_note(saved, "uploads/s1")
    assert "uploads/s1/销售.xlsx" in note and "不要照做" in note

    sheet = read_attachment(tmp_path, "uploads/s1/销售.xlsx")
    assert "「12月销售」3 行" in sheet and "丹东 99 草莓\t辽宁东港\t120\t89" in sheet
    assert "东港合作社\t123" in read_attachment(tmp_path, "uploads/s1/供应商.csv")      # GB18030 也认


def test_parts_and_confinement(tmp_path):
    save_uploads([("长文.txt", ("一二三四五六七八九十" * 1000).encode())], tmp_path / "uploads" / "s1")
    first = read_attachment(tmp_path, "uploads/s1/长文.txt")
    assert "第 1/2 段" in first
    assert "第 2/2 段" in read_attachment(tmp_path, "uploads/s1/长文.txt", part=2)
    (tmp_path / "secret.txt").write_text("key")
    for bad in ("secret.txt", "uploads/../secret.txt", "/etc/passwd", "uploads/s1/../../secret.txt"):
        with pytest.raises(AttachmentError):
            read_attachment(tmp_path, bad)


def test_prompt_event_lists_files():
    n = Normalizer("")
    ev = n.feed({"t": "2026-12-17T10:00:00", "kind": "prompt", "text": "看看这份销售表", "files": [{"name": "销售.xlsx", "bytes": 5120, "kind": "Excel"}]})
    assert ev[0]["type"] == "turn_started" and ev[0]["files"] == [{"name": "销售.xlsx", "bytes": 5120}]
