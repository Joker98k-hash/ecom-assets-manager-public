"""把 schema.sql 切成可逐条执行的语句（正确处理 CREATE TRIGGER 的 BEGIN…END）。"""

from __future__ import annotations

import re

_PRAGMA_LIKE = re.compile(r"(?is)^(PRAGMA\b.*|BEGIN|COMMIT)$")


def split_sql(text: str) -> list[str]:
    # 去掉行注释（本项目 schema 中没有字符串包含 "--"）
    cleaned_lines = []
    for line in text.splitlines():
        cleaned_lines.append(line.split("--", 1)[0] if "--" in line else line)
    body = "\n".join(cleaned_lines)

    statements: list[str] = []
    buffer: list[str] = []
    for chunk in body.split(";"):
        buffer.append(chunk)
        candidate = " ".join("".join(buffer).split())
        if not candidate:
            buffer = []
            continue
        if candidate.upper().startswith("CREATE TRIGGER") and not re.search(r"(?i)\bEND\s*$", candidate):
            buffer.append(";")
            continue
        if _PRAGMA_LIKE.match(candidate):
            buffer = []
            continue
        statements.append(candidate)
        buffer = []
    return statements
