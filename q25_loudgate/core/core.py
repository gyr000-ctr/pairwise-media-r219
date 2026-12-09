"""块级响度门限统计（现象：喂入粒度越细，汇总的响度与粗糙度偏得越多）。

契约：
- chunks 是可重复遍历的片段序列，每片是一串采样；block 是分析块长（采样数）。
- 分析块由连续 block 个采样组成，末尾不足一块的采样丢弃。
- 块内先取均方值，再取块内偏差的均方值（偏差相对该块均值）。
- 绝对门限：均方值小于 1.1725e-7 的块剔除。
- 相对门限：以通过绝对门限的块的均方值均值除以 10 为下限，均方值不大于该下限的块剔除。
- 结果给出完整块数、通过两级门限的块数、通过块均方值的均值、按 -0.691+10lg 换算的值、
  通过块内偏差均方值的均值。
- 任一调用里工作缓冲的字节数不得随输入规模增长。

错误编号：40001 块长非正、40002 块长超过 256、40003 采样为 NaN、40004 采样为无穷、
40005 没有采样或没有块通过门限、40006 采样存在但不足一块；块长不是整数、采样不是
数值时抛 TypeError。

实现要点：
- 块边界只由全局采样序号决定，与 chunks 的切分方式无关，因此整块 / 逐采样 / 随机切分
  走的是完全相同的计算路径，逐位一致。
- 每线程持有一个固定容量（block <= 256，即至多 2048 字节）的双精度块缓冲，跨调用复用；
  任何输入规模下都不再按规模分配。
- 相对门限依赖“通过绝对门限块的能量均值”，该均值必须先见完全部块，故对 chunks 做两遍
  流式扫描；两遍都是 O(1) 工作内存，不保存任何逐块结果。
- 块内求和使用 Kahan 补偿求和，误差与 math.fsum 同量级（相对偏差约 1e-16），
  且全程无堆分配。
"""

import math
import threading
from array import array

ABS_GATE = 1.1725e-7
MAX_BLOCK = 256

_INF = float("inf")
_NINF = float("-inf")

_ERR_BAD_BLOCK = 40001
_ERR_BLOCK_TOO_LARGE = 40002
_ERR_NAN = 40003
_ERR_INF = 40004
_ERR_NO_PASS = 40005
_ERR_SHORT = 40006

_STATS = {"calls": 0, "blocks": 0, "peak_bytes": 0, "alloc": 0}

# 每线程独立工作区：块缓冲容量只取决于块长（<= 256），与输入总规模无关。
_LOCAL = threading.local()


def reset_stats():
    """把本模块的计数器清零。"""
    for k in _STATS:
        _STATS[k] = 0


def stats():
    """返回计数器：调用次数、最近一次成块数、工作缓冲峰值字节、工作缓冲分配次数。"""
    return dict(_STATS)


def _workspace(block):
    """取本线程可复用的固定容量块缓冲；仅在容量不足时才重新分配一次。"""
    buf = getattr(_LOCAL, "buf", None)
    cap = getattr(_LOCAL, "cap", 0)
    if buf is None or cap < block:
        buf = array("d", [0.0]) * block
        _LOCAL.buf = buf
        _LOCAL.cap = block
        used = block * 8
        _STATS["alloc"] += 1
        if used > _STATS["peak_bytes"]:
            _STATS["peak_bytes"] = used
    return buf


def _check_sample(x):
    # bool 是 int 的子类，但采样语义上不接受布尔值。
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        raise TypeError("采样必须是数值，得到 %r" % (type(x).__name__,))
    if x != x:  # NaN 是唯一不等于自身的值
        raise ValueError(_ERR_NAN)
    if x == _INF or x == _NINF:
        raise ValueError(_ERR_INF)


def measure(chunks, block):
    """返回 {"blocks", "kept", "energy", "lufs", "rough"}。"""
    if isinstance(block, bool) or not isinstance(block, int):
        raise TypeError("块长必须是整数，得到 %r" % (type(block).__name__,))
    if block <= 0:
        raise ValueError(_ERR_BAD_BLOCK)
    if block > MAX_BLOCK:
        raise ValueError(_ERR_BLOCK_TOO_LARGE)

    _STATS["calls"] += 1
    buf = _workspace(block)

    # ---- 第一遍：校验采样、统计完整块与通过绝对门限块的能量均值（相对门限下限）----
    total = 0
    nblk = 0
    npass = 0
    pos = 0
    sum_pass = 0.0
    comp_pass = 0.0
    for chunk in chunks:
        for x in chunk:
            _check_sample(x)
            total += 1
            buf[pos] = float(x)
            pos += 1
            if pos == block:
                s = 0.0
                c = 0.0
                for i in range(block):
                    z = buf[i]
                    y = z * z - c
                    t = s + y
                    c = (t - s) - y
                    s = t
                energy = s / block
                nblk += 1
                if energy >= ABS_GATE:
                    npass += 1
                    y = energy - comp_pass
                    t = sum_pass + y
                    comp_pass = (t - sum_pass) - y
                    sum_pass = t
                pos = 0

    if total == 0:
        raise ValueError(_ERR_NO_PASS)
    if nblk == 0:
        raise ValueError(_ERR_SHORT)
    if npass == 0:
        raise ValueError(_ERR_NO_PASS)

    limit = (sum_pass / npass) / 10.0

    # ---- 第二遍：重算块统计并施加两级门限，聚合保留块的能量与粗糙度 ----
    nblk = 0
    kept = 0
    pos = 0
    sum_energy = 0.0
    comp_energy = 0.0
    sum_rough = 0.0
    comp_rough = 0.0
    for chunk in chunks:
        for x in chunk:
            buf[pos] = float(x)
            pos += 1
            if pos == block:
                # 能量：与第一遍完全相同的 Kahan 路径，保证门限判定逐位一致。
                s = 0.0
                c = 0.0
                for i in range(block):
                    z = buf[i]
                    y = z * z - c
                    t = s + y
                    c = (t - s) - y
                    s = t
                energy = s / block

                if energy >= ABS_GATE and energy > limit:
                    # 均值：首采样平移后补偿求和，规避大直流偏置下的抵消。
                    shift = buf[0]
                    sm = 0.0
                    cm = 0.0
                    for i in range(block):
                        y = (buf[i] - shift) - cm
                        t = sm + y
                        cm = (t - sm) - y
                        sm = t
                    mean = shift + sm / block

                    # 粗糙度：偏差平方的块内均值。
                    sr = 0.0
                    cr = 0.0
                    for i in range(block):
                        d = buf[i] - mean
                        y = d * d - cr
                        t = sr + y
                        cr = (t - sr) - y
                        sr = t
                    rough = sr / block

                    kept += 1
                    y = energy - comp_energy
                    t = sum_energy + y
                    comp_energy = (t - sum_energy) - y
                    sum_energy = t

                    y = rough - comp_rough
                    t = sum_rough + y
                    comp_rough = (t - sum_rough) - y
                    sum_rough = t

                nblk += 1
                pos = 0

    if kept == 0:
        raise ValueError(_ERR_NO_PASS)

    energy = sum_energy / kept
    rough = sum_rough / kept
    lufs = -0.691 + 10.0 * math.log10(energy)

    _STATS["blocks"] = nblk
    return {"blocks": nblk, "kept": kept, "energy": energy,
            "lufs": lufs, "rough": rough}
