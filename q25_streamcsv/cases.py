"""CSV 语料、两条参照与切分工具（种子生成，验收侧另有未公开文本）。

expected 用标准库的现成读取器给出记录表；baseline_records 是另一份刻意写得又长又慢、
一次读完整段文本的参照实现。
"""
import csv
import io
import random

CAP = 2048
PUBLIC = ("plain", "quoted", "mixed", "wide", "blank", "empty")


def _field(rnd, kind):
    if kind == "plain":
        return "".join(rnd.choice("abcdefghij0123456789") for _ in range(rnd.randint(0, 20)))
    if kind == "comma":
        return "x," + "".join(rnd.choice("mnop") for _ in range(rnd.randint(0, 8)))
    if kind == "quote":
        return 'a""b' + rnd.choice(("", "c", '""'))
    if kind == "newline":
        return "l1\nl2" + rnd.choice(("", "\n"))
    return ""


def _row_text(rnd, width, kinds):
    parts = []
    for j in range(width):
        kind = kinds[j % len(kinds)]
        v = _field(rnd, kind)
        if kind in ("comma", "newline") or '"' in v:
            parts.append('"' + v + '"')
        else:
            parts.append(v)
    return ",".join(parts)


def make(case="plain", seed=7, n=None):
    """返回整段文本。"""
    rnd = random.Random(seed)
    if case == "empty":
        return ""
    if case == "plain":
        rows = [_row_text(rnd, 6, ("plain",)) for _ in range(40)]
        return "\n".join(rows) + "\n"
    if case == "quoted":
        rows = [_row_text(rnd, 5, ("comma", "newline", "quote")) for _ in range(30)]
        return "\n".join(rows) + "\n"
    if case == "mixed":
        rows = [_row_text(rnd, 7, ("plain", "comma", "quote", "newline")) for _ in range(40)]
        return "\n".join(rows)
    if case == "wide":
        rows = [_row_text(rnd, 24, ("plain", "comma")) for _ in range(12)]
        return "\n".join(rows) + "\n"
    if case == "blank":
        return "a,b\n\n\nc\n"
    if case == "bulk":
        total = n or 1 << 20
        out = []
        size = 0
        k = 0
        while size < total:
            row = _row_text(rnd, 8, ("plain", "comma"))
            out.append(row)
            size += len(row) + 1
            k += 1
        return "\n".join(out) + "\n"
    raise ValueError(case)


def big_field(seed=3, size=600):
    rnd = random.Random(seed)
    return '"' + "".join(rnd.choice("abc,0123") for _ in range(size)) + '"'


def malformed(case):
    """返回 (文本, 错误编号)。"""
    if case == "unterminated":
        return 'a,"bcd\n', 40001
    if case == "unterminated_escaped":
        return 'a,"b""c', 40001
    if case == "midquote":
        return 'ab"cd,e\n', 40002
    if case == "afterquote":
        return '"ab"cd,e\n', 40005
    if case == "toolong":
        return "x," + "y" * (CAP + 1) + "\n", 40003
    if case == "nul":
        return "a,b\x00c\n", 40004
    raise ValueError(case)


def expected(text):
    """标准库读取器给出的记录表（独立参照之一）。"""
    return [list(r) for r in csv.reader(io.StringIO(text))]


def baseline_records(text):
    """另一份参照：一次读完整段文本，逐字符扫描，正确但极慢。"""
    out = []
    row = []
    cell = []
    inq = False
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\x00":
            raise ValueError(40004)
        if inq:
            if ch == '"':
                if i + 1 < n and text[i + 1] == '"':
                    cell.append('"')
                    i += 2
                    continue
                inq = False
                i += 1
                if len(cell) > CAP:
                    raise ValueError(40003)
                continue
            cell.append(ch)
            if len(cell) > CAP:
                raise ValueError(40003)
            i += 1
            continue
        if ch == '"':
            if cell:
                raise ValueError(40002)
            inq = True
            i += 1
            continue
        if ch == ",":
            row.append("".join(cell))
            cell = []
            i += 1
            continue
        if ch == "\n":
            if not row and not cell:
                out.append([])
                i += 1
                continue
            row.append("".join(cell))
            cell = []
            out.append(row)
            row = []
            i += 1
            continue
        cell.append(ch)
        if len(cell) > CAP:
            raise ValueError(40003)
        i += 1
    if inq:
        raise ValueError(40001)
    if row or cell:
        row.append("".join(cell))
        out.append(row)
    return out


def split(data, mode="whole", seed=7, k=8):
    """把整段文本切成片段（whole / one / random / at）。"""
    n = len(data)
    if mode == "whole":
        return [data]
    if mode == "one":
        return [data[i:i + 1] for i in range(n)]
    if mode == "random":
        rnd = random.Random(seed)
        if n <= 1:
            return [data]
        cuts = sorted(rnd.sample(range(1, n), min(k, n - 1)))
        out = []
        prev = 0
        for c in cuts:
            out.append(data[prev:c])
            prev = c
        out.append(data[prev:])
        return out
    raise ValueError(mode)
