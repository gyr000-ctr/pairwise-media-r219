"""CSV 流的流式解析（现象：按上游粒度切开后行被截断、引号里的逗号被当成分隔符）。

契约：
- parse(chunks, emit)：chunks 是可迭代的字节片段（任意切分，含逐字节切），
  emit(record) 在每条记录完成时被调用一次，record 是字段字符串列表。
- 记录分隔符是单个换行字节；行尾换行不额外产生记录；整段里连续两个换行之间的
  空行算作一条零字段记录。
- 字段分隔符是逗号；字段可以整体被双引号包起来，引号内允许逗号与换行；
  引号内连续两个双引号表示一个双引号字符。
- 不足一个字段缓冲上限的字段直接放行；单个字段超过 2048 字节即拒绝。
- 返回 {"rows", "fields", "bytes"}：记录条数、字段总数、消费的字节数。
- 每次调用只允许持有与字段上限同量级的工作缓冲，不得随文本长度增长。

错误编号：40001 结尾处引号未闭合、40002 未引用字段里出现双引号、
40003 单个字段超过 2048 字节、40004 出现 NUL 字节、40005 闭合引号之后不是
逗号也不是行尾。接收者不是可调用对象时抛 TypeError。

实现说明：解析状态全部是 parse 调用内的栈上局部变量，因此任意切分（包括把一个
双引号转义对切到两个片段里）都能无损续接。字段字节累积在每个线程一份、容量
CAP 的可复用 bytearray 中，跨调用不重新分配；记录列表与字段字符串是回调契约
要求的交付对象，用后即由引用计数回收。
"""

import threading
from codecs import ascii_decode as _ascii_decode

CAP = 2048

# 固定五位错误编号（ValueError.args[0]）。
E_UNTERMINATED = 40001
E_MIDQUOTE = 40002
E_TOOLONG = 40003
E_NUL = 40004
E_AFTER_QUOTE = 40005

_QUOTE = 0x22
_COMMA = 0x2C
_LF = 0x0A
_NUL = 0x00

# 字段/扫描状态。
_EMPTY = 0   # 位于字段起点：还没有任何字段字节
_PLAIN = 1   # 正在累积未引用字段
_QUOTED = 2  # 正在引号内部
_QESC = 3    # 引号内刚看到一个双引号，待下一字节判定转义或闭合
_CLOSED = 4  # 引号刚闭合，下一字节必须是逗号、行尾或流结束

_STATS = {"calls": 0, "rows": 0, "fields": 0, "peak_bytes": 0, "alloc": 0}

_tls = threading.local()


def reset_stats():
    """把本模块的计数器清零。"""
    for k in _STATS:
        _STATS[k] = 0


def stats():
    """返回计数器：调用次数、最近一次记录条数、字段总数、工作缓冲峰值字节、分配次数。"""
    return dict(_STATS)


class _FieldBuffer:
    """线程私有的定长字段缓冲；跨 parse 调用复用同一块 CAP 字节内存。

    view 是缓冲上的只读长度视图来源：取前 idx 字节时切片只是 memoryview 视图，
    ascii_decode 经缓冲协议直接读这块内存，字段收尾不产生额外的字节拷贝。
    """

    __slots__ = ("buf", "view")

    def __init__(self):
        self.buf = bytearray(CAP)
        self.view = memoryview(self.buf)


def _field_buffer():
    fb = getattr(_tls, "field_buffer", None)
    if fb is None:
        fb = _FieldBuffer()
        _tls.field_buffer = fb
        # 仅在该线程首次需要缓冲时计一次分配；复算时为 0。
        _STATS["alloc"] += 1
    return fb


def parse(chunks, emit):
    """流式解析，返回 {"rows", "fields", "bytes"}。

    chunks 为字节片段可迭代对象；emit 接收每条记录的字段字符串列表。
    任一畸形输入抛出 ValueError(固定错误编号)；本次调用的局部状态随栈展开，
    下一次调用从干净状态开始，同一入口可继续解析后续片段。
    """
    if not callable(emit):
        raise TypeError("emit 必须是可调用的记录接收者")

    # 便利兼容：直接传入一整段 bytes/bytearray/memoryview 时按单个片段处理；
    # 契约主路径仍是“字节片段的可迭代对象”（任意切分）。
    if isinstance(chunks, (bytes, bytearray, memoryview)):
        chunks = (chunks,)

    fb = _field_buffer()
    buf = fb.buf
    view = fb.view
    decode_field = _ascii_decode

    mode = _EMPTY
    idx = 0          # 当前字段已累积的输出字节数
    rec = []         # 当前记录已收尾的字段
    rows = 0
    fields = 0
    consumed = 0
    peak = 0

    for chunk in chunks:
        consumed += len(chunk)
        for b in chunk:
            # NUL 在任何状态下都是 40004（与只读参照的首条检查一致）。
            if b == _NUL:
                raise ValueError(E_NUL)

            if mode == _QUOTED:
                if b == _QUOTE:
                    mode = _QESC
                else:
                    if idx >= CAP:
                        raise ValueError(E_TOOLONG)
                    buf[idx] = b
                    idx += 1
                    if idx > peak:
                        peak = idx
                continue

            if mode == _QESC:
                if b == _QUOTE:
                    # 引号内连续两个双引号 -> 一个字面双引号。
                    if idx >= CAP:
                        raise ValueError(E_TOOLONG)
                    buf[idx] = _QUOTE
                    idx += 1
                    if idx > peak:
                        peak = idx
                    mode = _QUOTED
                    continue
                # 待判定的引号是闭合引号；当前字节是闭合后的第一个字节，
                # 按 40005 的要求必须是逗号或行尾（流结束在循环外处理）。
                mode = _CLOSED
                if b == _COMMA:
                    rec.append(decode_field(view[:idx], "strict")[0])
                    idx = 0
                    mode = _EMPTY
                elif b == _LF:
                    rec.append(decode_field(view[:idx], "strict")[0])
                    rows += 1
                    fields += len(rec)
                    emit(rec)
                    rec = []
                    idx = 0
                    mode = _EMPTY
                else:
                    raise ValueError(E_AFTER_QUOTE)
                continue

            if mode == _CLOSED:
                if b == _COMMA:
                    rec.append(decode_field(view[:idx], "strict")[0])
                    idx = 0
                    mode = _EMPTY
                elif b == _LF:
                    rec.append(decode_field(view[:idx], "strict")[0])
                    rows += 1
                    fields += len(rec)
                    emit(rec)
                    rec = []
                    idx = 0
                    mode = _EMPTY
                else:
                    raise ValueError(E_AFTER_QUOTE)
                continue

            if mode == _EMPTY:
                if b == _QUOTE:
                    mode = _QUOTED
                elif b == _COMMA:
                    # 空字段（逗号前/连续逗号之间）。
                    rec.append("")
                elif b == _LF:
                    if rec:
                        # 行尾紧跟逗号：最后一个字段是空字段，如 "a," -> ["a", ""]。
                        rec.append("")
                        rows += 1
                        fields += len(rec)
                        emit(rec)
                        rec = []
                    else:
                        # 整行没有任何字段或分隔符：连续空行中的一条零字段记录。
                        rows += 1
                        emit([])
                else:
                    if idx >= CAP:
                        raise ValueError(E_TOOLONG)
                    buf[idx] = b
                    idx += 1
                    if idx > peak:
                        peak = idx
                    mode = _PLAIN
                continue

            # mode == _PLAIN：未引用字段正在累积。
            if b == _QUOTE:
                raise ValueError(E_MIDQUOTE)
            if b == _COMMA:
                rec.append(decode_field(view[:idx], "strict")[0])
                idx = 0
                mode = _EMPTY
            elif b == _LF:
                rec.append(decode_field(view[:idx], "strict")[0])
                rows += 1
                fields += len(rec)
                emit(rec)
                rec = []
                idx = 0
                mode = _EMPTY
            else:
                if idx >= CAP:
                    raise ValueError(E_TOOLONG)
                buf[idx] = b
                idx += 1
                if idx > peak:
                    peak = idx

    # 流结束：处理跨片段收尾。
    if mode == _QUOTED:
        # 引号始终未闭合（含 "" 转义对之后仍无闭合引号）。
        raise ValueError(E_UNTERMINATED)

    if mode == _QESC:
        # 最后一个字节是引号内的双引号且后面没有字节：它按闭合引号处理。
        mode = _CLOSED

    if mode == _CLOSED:
        rec.append(decode_field(view[:idx], "strict")[0])
        rows += 1
        fields += len(rec)
        emit(rec)
    elif mode == _PLAIN:
        rec.append(decode_field(view[:idx], "strict")[0])
        rows += 1
        fields += len(rec)
        emit(rec)
    elif mode == _EMPTY and rec:
        # 以逗号结尾：末尾还有一个空字段，如 "a,b," -> ["a", "b", ""]。
        rec.append("")
        rows += 1
        fields += len(rec)
        emit(rec)
    # mode == _EMPTY 且 rec 为空：空输入或空行已在换行处交付，不再产生记录。

    _STATS["calls"] += 1
    _STATS["rows"] = rows
    _STATS["fields"] = fields
    _STATS["peak_bytes"] = peak
    return {"rows": rows, "fields": fields, "bytes": consumed}
