"""速率区间统计在边界上抖动（现象：同一串事件分组成不同批次后，峰值与总量都对不上）。

契约：
- summary(batches, window)：batches 是可迭代的事件序列，每个事件是 (时间戳, 权重)；
  时间戳以纳秒计、非负整数，整段严格递增；window 是区间长度（纳秒）。
- 结果给出：事件条数、权重总和、被事件覆盖到的等长对齐区间的个数、
  以及每个事件各自起始、长度恰为 window 的区间内权重和的最大值与该最大值对应的最早时间戳。
- 分组方式不得影响结果：同一串事件按任意批次切开、甚至一条一批，结果必须一致。
- 任一调用里工作缓冲的字节数不得随事件数增长。

错误编号：40001 区间长度非正、40002 区间长度超过 1e9、40003 权重为 NaN 或无穷、
40004 时间戳不是非负整数、40005 时间戳重复或回退、40006 单个区间内同时可见的事件超过 128 条。
区间长度不是整数时抛 TypeError。空输入返回 0、0.0、0、0.0、-1。

实现要点：
- 单遍流式：事件只读一遍，分组边界不参与任何计算，因此任意批次切分结果逐位一致。
- 滑动窗口：deque 保存当前最早未关闭锚点区间内的全部事件（≤128 条，有界），
  每个事件进/出各一次，摊还 O(1)；锚点关闭时记录区间和，严格大于才更新峰值，
  并列极值自然保留最早时间戳。
- 总量与窗口和各自使用 Neumaier 补偿累加（加减同一套），正负抵消下误差
  ~2·eps²·Σ|w|，相对精确值远低于 1e-12。
- 工作区为线程局部复用的 deque：跨调用不重复分配，8 线程各自独立互不影响；
  暂存峰值只与 128 条上限有关，不随事件数增长。
"""
import math
import threading
from collections import deque

WIN_MAX = 1000000000
CAP = 128

_STATS = {"calls": 0, "events": 0, "peak_bytes": 0, "alloc": 0}
_TLS = threading.local()


def reset_stats():
    """把本模块的计数器清零。"""
    for k in _STATS:
        _STATS[k] = 0


def stats():
    """返回计数器：调用次数、最近一次事件条数、工作缓冲峰值字节、分配次数。"""
    return dict(_STATS)


def _workspace():
    """取本线程复用的滑动窗口缓冲；只在首次使用时分配一次。"""
    dq = getattr(_TLS, "dq", None)
    if dq is None:
        dq = deque()
        _TLS.dq = dq
        _STATS["alloc"] += 1
    return dq


def summary(batches, window):
    """返回 {"n", "weight", "buckets", "peak", "peak_at"}。"""
    if isinstance(window, bool) or not isinstance(window, int):
        raise TypeError("window 必须是整数（纳秒）")
    if window <= 0:
        raise ValueError(40001)
    if window > WIN_MAX:
        raise ValueError(40002)

    dq = _workspace()
    dq.clear()
    _STATS["calls"] += 1

    n = 0
    buckets = 0
    prev_t = -1
    prev_b = -1
    tot_s = 0.0  # 总量：Neumaier 主和
    tot_c = 0.0  # 总量：补偿项
    win_s = 0.0  # 窗口和：Neumaier 主和
    win_c = 0.0  # 窗口和：补偿项
    best = None
    best_at = -1
    maxdq = 0
    isfinite = math.isfinite

    for batch in batches:
        for e in batch:
            t = e[0]
            w = e[1]
            if type(t) is not int or t < 0:
                raise ValueError(40004)
            if t <= prev_t:
                raise ValueError(40005)
            prev_t = t
            if not isfinite(w):
                raise ValueError(40003)

            # 关闭区间右端不超过 t 的锚点：此时 deque 里恰是其完整区间
            edge = t - window
            while dq and dq[0][0] <= edge:
                s = win_s + win_c
                if best is None or s > best:
                    best = s
                    best_at = dq[0][0]
                x = -dq[0][1]
                ts = win_s + x
                if abs(win_s) >= abs(x):
                    win_c += (win_s - ts) + x
                else:
                    win_c += (x - ts) + win_s
                win_s = ts
                dq.popleft()

            dq.append(e)
            m = len(dq)
            if m > CAP:
                raise ValueError(40006)
            if m > maxdq:
                maxdq = m

            # 窗口和累加（Neumaier）
            ts = win_s + w
            if abs(win_s) >= abs(w):
                win_c += (win_s - ts) + w
            else:
                win_c += (w - ts) + win_s
            win_s = ts

            # 总量累加（Neumaier）
            ts = tot_s + w
            if abs(tot_s) >= abs(w):
                tot_c += (tot_s - ts) + w
            else:
                tot_c += (w - ts) + tot_s
            tot_s = ts

            b = t // window
            if b != prev_b:
                prev_b = b
                buckets += 1
            n += 1

    # 流结束：关闭剩余锚点
    while dq:
        s = win_s + win_c
        if best is None or s > best:
            best = s
            best_at = dq[0][0]
        x = -dq[0][1]
        ts = win_s + x
        if abs(win_s) >= abs(x):
            win_c += (win_s - ts) + x
        else:
            win_c += (x - ts) + win_s
        win_s = ts
        dq.popleft()

    _STATS["events"] = n
    pb = 256 + maxdq * 8
    if pb > _STATS["peak_bytes"]:
        _STATS["peak_bytes"] = pb

    if best is None:
        best = 0.0
    return {"n": n, "weight": tot_s + tot_c, "buckets": buckets,
            "peak": best, "peak_at": best_at}
