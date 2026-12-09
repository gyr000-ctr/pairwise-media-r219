"""速率区间语料、两条参照与切分工具（种子生成，验收侧另有未公开规模）。

事件是 (时间戳, 权重)，时间戳以纳秒计、整段严格递增。
"""
import math
import random

CAP = 128
WIN_MAX = 1000000000
PUBLIC = ("uniform", "bursty", "sparse", "tie", "cancel", "small", "empty")


def make(case="uniform", seed=7, n=None):
    """返回 (批次列表, 区间长度)。"""
    rnd = random.Random(seed)
    if case == "empty":
        return [], 1000
    if case == "uniform":
        win = 8000
        ev = []
        t = 0
        for i in range(200):
            t += 1000
            ev.append((t, rnd.uniform(0.5, 1.5)))
        return [ev[i:i + 17] for i in range(0, len(ev), 17)], win
    if case == "bursty":
        win = 3000
        ev = []
        t = 500
        for k in range(40):
            for j in range(8):
                ev.append((t + j * 60, rnd.uniform(0.8, 1.2)))
            t += 2500
        return [ev[i:i + 13] for i in range(0, len(ev), 13)], win
    if case == "sparse":
        win = 100000000
        return [[(200000000 * (i + 1), float(i + 1))] for i in range(24)], win
    if case == "tie":
        win = 1000
        return [[(0, 1.0), (500, 1.0), (1000, 1.0), (1500, 1.0), (100000, 2.0),
                 (100500, 1.0)]], win
    if case == "cancel":
        win = 1000
        ev = [(0, 1e16), (10, -1e16), (20, 1.0), (30, 1.0),
              (5000, 5e15), (5010, -5e15), (5020, 2.0), (5030, 2.0)]
        return [ev[:4], ev[4:]], win
    if case == "small":
        win = 400
        ev = [(0, 1.0), (100, 2.0), (200, 3.0), (399, 4.0), (400, 5.0), (700, 6.0)]
        return [ev[:2], ev[2:4], ev[4:]], win
    if case == "overflow":
        win = 1000000
        return [[(i, 1.0) for i in range(CAP + 4)]], win
    if case == "bulk":
        win = 2000
        total = n or 20000
        ev = []
        t = 0
        step = 60
        for i in range(total):
            t += step
            ev.append((t, rnd.uniform(0.0, 2.0)))
        return [ev[i:i + 64] for i in range(0, len(ev), 64)], win
    raise ValueError(case)


def flatten(batches):
    out = []
    for b in batches:
        out.extend(b)
    return out


def expected(batches, window):
    """独立算法：每个事件各扫一遍后段，全部用 fsum 归约，O(n^2)。"""
    ev = flatten(batches)
    if not ev:
        return {"n": 0, "weight": 0.0, "buckets": 0, "peak": 0.0, "peak_at": -1}
    n = len(ev)
    best = None
    best_at = -1
    for i in range(n):
        t = ev[i][0]
        seg = [w for (u, w) in ev[i:] if u < t + window]
        s = math.fsum(seg)
        if best is None or s > best:
            best = s
            best_at = t
    buckets = len({ev[i][0] // window for i in range(n)})
    return {"n": n, "weight": math.fsum([w for (_t, w) in ev]), "buckets": buckets,
            "peak": best, "peak_at": best_at}


def baseline_summary(batches, window):
    """只读参照：先摊平再按每个锚点重扫，正确但慢得多。"""
    ev = []
    for b in batches:
        for pair in b:
            ev.append((int(pair[0]), float(pair[1])))
    if not ev:
        return {"n": 0, "weight": 0.0, "buckets": 0, "peak": 0.0, "peak_at": -1}
    for i in range(1, len(ev)):
        if ev[i][0] <= ev[i - 1][0]:
            raise ValueError(40005)
    best = -1e308
    best_at = -1
    for i in range(len(ev)):
        t = ev[i][0]
        acc = 0.0
        j = i
        while j < len(ev) and ev[j][0] < t + window:
            acc = acc + ev[j][1]
            j += 1
        if acc > best:
            best = acc
            best_at = t
    seen = []
    for (_t, _w) in ev:
        k = _t // window
        if not seen or seen[-1] != k:
            seen.append(k)
    tot = 0.0
    for (_t, w) in ev:
        tot = tot + w
    return {"n": len(ev), "weight": tot, "buckets": len(set(_t // window for (_t, _w) in ev)),
            "peak": best, "peak_at": best_at}


def split(batches, mode="whole", seed=7, k=3):
    """把同一串事件重新分组（whole / one / random）。"""
    ev = flatten(batches)
    if mode == "whole":
        return [ev] if ev else []
    if mode == "one":
        return [[e] for e in ev]
    if mode == "random":
        rnd = random.Random(seed)
        n = len(ev)
        if n <= 1:
            return [ev] if ev else []
        cuts = sorted(rnd.sample(range(1, n), min(k, n - 1)))
        out = []
        prev = 0
        for c in cuts:
            out.append(ev[prev:c])
            prev = c
        out.append(ev[prev:])
        return out
    raise ValueError(mode)
