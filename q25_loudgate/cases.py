"""块级门限统计的种子语料与期望值。

公开构造（make）与切分（split）都按种子现场生成；验收侧另有未公开的种子与规模。
"""
import array
import math
import random

ABS_GATE = 1.1725e-7
PUBLIC = ("speech", "dc", "sub", "mixed", "short", "silence", "empty")


def _arr(vals):
    return array.array("d", vals)


def make(case="speech", seed=7, n=None, block=None):
    """返回 (片段列表, 块长)。片段可重复遍历。"""
    rnd = random.Random(seed)
    if case == "empty":
        return [], 64
    if case == "speech":
        B = block or 64
        chunks = []
        for k in range(300):
            if k % 7 in (0, 1):
                amp = 1e-4
            elif k % 7 in (2, 3, 4):
                amp = 1.0
            else:
                amp = 0.002
            chunks.append(_arr([rnd.uniform(-amp, amp) for _ in range(B)]))
        return chunks, B
    if case == "dc":
        B = block or 128
        chunks = []
        for k in range(64):
            base = 1e6 if k % 2 == 0 else 3e5
            chunks.append(_arr([base + 1e-3 * rnd.uniform(-1.0, 1.0) for _ in range(B)]))
        return chunks, B
    if case == "sub":
        B = block or 32
        chunks = []
        for k in range(48):
            if k % 3 == 0:
                vals = [1e-155 * rnd.uniform(-1.0, 1.0) for _ in range(B)]
                vals[0] = 1e150
            elif k % 3 == 1:
                vals = [1e150 * rnd.uniform(0.5, 1.0) for _ in range(B)]
            else:
                vals = [rnd.uniform(-2.0, 2.0) for _ in range(B)]
            chunks.append(_arr(vals))
        return chunks, B
    if case == "mixed":
        B = block or 16
        chunks = []
        for k in range(200):
            if k % 5 == 0:
                amp = 1e-3
            elif k % 5 == 1:
                amp = 0.05
            elif k % 5 == 2:
                amp = 2.0
            else:
                amp = 0.3
            chunks.append(_arr([rnd.uniform(-amp, amp) for _ in range(B)]))
        return chunks, B
    if case == "short":
        B = block or 64
        return [_arr([rnd.uniform(-1.0, 1.0) for _ in range(B - 9)])], B
    if case == "silence":
        B = block or 64
        return [_arr([0.0] * B) for _ in range(5)], B
    if case == "bulk":
        B = block or 128
        total = n or 65536
        out = []
        left = total
        while left > 0:
            take = B if left >= B else left
            amp = 1.0 if (len(out) % 3) else 2e-4
            out.append(_arr([rnd.uniform(-amp, amp) for _ in range(take)]))
            left -= take
        return out, B
    raise ValueError(case)


def flat(chunks):
    out = array.array("d")
    for c in chunks:
        out.extend(c)
    return out


def split(chunks, mode="whole", seed=7, k=8):
    """把同一个采样序列重新切成片段列表（whole / one / random）。"""
    data = flat(chunks)
    if mode == "whole":
        return [data]
    if mode == "one":
        return [_arr([v]) for v in data]
    if mode == "random":
        rnd = random.Random(seed)
        n = len(data)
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


def _blocks(data, B):
    nb = len(data) // B
    return [data[i * B:(i + 1) * B] for i in range(nb)]


def expected(chunks, block):
    """独立算法：先取块首作平移量再求均值与偏差平方和（全部用 fsum）。"""
    data = flat(chunks)
    blks = _blocks(data, block)
    if not blks:
        raise ValueError(40005 if len(data) == 0 else 40006)
    energy = []
    rough = []
    for b in blks:
        shift = b[0]
        mu = shift + math.fsum([x - shift for x in b]) / block
        e = math.fsum([x * x for x in b]) / block
        ss = math.fsum([(x - mu) * (x - mu) for x in b]) / block
        energy.append(e)
        rough.append(ss)
    passed = [i for i in range(len(blks)) if energy[i] >= ABS_GATE]
    if not passed:
        raise ValueError(40005)
    mean_abs = math.fsum([energy[i] for i in passed]) / len(passed)
    lim = mean_abs / 10.0
    keep = [i for i in passed if energy[i] > lim]
    if not keep:
        raise ValueError(40005)
    en = math.fsum([energy[i] for i in keep]) / len(keep)
    ro = math.fsum([rough[i] for i in keep]) / len(keep)
    return {"blocks": len(blks), "kept": len(keep), "energy": en,
            "lufs": -0.691 + 10.0 * math.log10(en), "rough": ro}
