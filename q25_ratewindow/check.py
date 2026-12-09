"""公开检查：只断分组等价、错误编号、资源与规模稳定性。

精确期望与隐藏构造在验收侧另有一套；改动本文件的断言或阈值即视为对应约束未完成。
"""
import math
import gc
import sys
import threading
import time
import tracemalloc
from decimal import Decimal, getcontext

import bench
import cases
import core

REL = 1e-12
PEAK_MAX = 4096
SCALE_TOL = 0.90
SCALE_TOL_RATIO = 1.10
CAP = cases.CAP
getcontext().prec = 60


def fail(msg):
    print("FAIL %s" % msg)
    sys.exit(1)


def close(a, b):
    a = float(a)
    b = float(b)
    return abs(a - b) <= REL * max(abs(a), abs(b), 1e-300)


def verify(got, exp, tag):
    if not isinstance(got, dict):
        fail("%s 返回值不是字典" % tag)
    for k in ("n", "buckets", "peak_at"):
        if got.get(k) != exp[k]:
            fail("%s %s=%r 期望 %r" % (tag, k, got.get(k), exp[k]))
    for k in ("weight", "peak"):
        if not close(got.get(k, float("nan")), exp[k]):
            fail("%s %s=%r 期望 %r" % (tag, k, got.get(k), exp[k]))


def oracle(batches, window):
    """第二条参照：按时间戳二分定位每个锚点的区间终点，逐段 fsum。"""
    ev = cases.flatten(batches)
    if not ev:
        return {"n": 0, "weight": 0.0, "buckets": 0, "peak": 0.0, "peak_at": -1}
    ts = [e[0] for e in ev]
    w = [e[1] for e in ev]
    n = len(ts)
    best = None
    best_at = -1
    for i in range(n):
        lo = i
        hi = n
        edge = ts[i] + window
        while lo < hi:
            mid = (lo + hi) // 2
            if ts[mid] < edge:
                lo = mid + 1
            else:
                hi = mid
        s = math.fsum(w[i:lo])
        if best is None or s > best:
            best = s
            best_at = ts[i]
    buckets = 1
    for i in range(1, n):
        if ts[i] // window != ts[i - 1] // window:
            buckets += 1
    return {"n": n, "weight": math.fsum(w), "buckets": buckets,
            "peak": best, "peak_at": best_at}


def exact_weight(batches):
    tot = Decimal(0)
    for b in batches:
        for t, w in b:
            tot += Decimal(w)
    return float(tot)


def peak_of(fn):
    tracemalloc.start()
    tracemalloc.reset_peak()
    r = fn()
    _cur, pk = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return r, pk


def expect_error(fn, code):
    try:
        fn()
    except ValueError as e:
        if not e.args or e.args[0] != code:
            fail("错误编号 %r 期望 %d" % (e.args[:1], code))
    except Exception as e:  # noqa: BLE001
        fail("抛了 %r 期望 ValueError(%d)" % (type(e).__name__, code))
    else:
        fail("错误构造 %d 未报错" % code)


def main():
    # 一、分组矩阵：整段 / 逐事件 / 随机分组
    for case in cases.PUBLIC:
        bs, win = cases.make(case, 11)
        exp = cases.expected(bs, win)
        verify(core.summary(bs, win), exp, case)
        for mode in ("whole", "one"):
            verify(core.summary(cases.split(bs, mode), win), exp, "%s/%s" % (case, mode))
        for seed in (1, 4, 17, 33):
            verify(core.summary(cases.split(bs, "random", seed=seed, k=seed % 11 + 2), win),
                   exp, "%s/random%d" % (case, seed))
        verify(core.summary(bs, win), oracle(bs, win), case + "/oracle")

    # 二、任意分组：短流枚举全部两个切点，再跑 1000 组随机分组
    bs, win = cases.make("small", 7)
    ev = cases.flatten(bs)
    exp = cases.expected(bs, win)
    n = len(ev)
    for i in range(n + 1):
        for j in range(i, n + 1):
            verify(core.summary([ev[:i], ev[i:j], ev[j:]], win), exp, "切点(%d,%d)" % (i, j))
    bs, win = cases.make("uniform", 71)
    exp = cases.expected(bs, win)
    for seed in range(1000):
        verify(core.summary(cases.split(bs, "random", seed=seed, k=seed % 19 + 2), win),
               exp, "随机分组 seed=%d" % seed)

    # 三、精度：正负抵消的总权重与区间峰值
    bs, win = cases.make("cancel", 13)
    got = core.summary(bs, win)
    verify(got, cases.expected(bs, win), "cancel/参照")
    if not close(got["weight"], exact_weight(bs)):
        fail("cancel 权重 %r 与精确值 %r 不符" % (got["weight"], exact_weight(bs)))
    if got["peak"] <= 0.0:
        fail("cancel 峰值应为正")

    # 四、错误编号
    bs, win = cases.make("uniform", 5)
    ev = cases.flatten(bs)
    expect_error(lambda: core.summary(bs, 0), 40001)
    expect_error(lambda: core.summary(bs, -5), 40001)
    expect_error(lambda: core.summary(bs, CAP), 40001) if False else None
    expect_error(lambda: core.summary(bs, 1000000001), 40002)
    expect_error(lambda: core.summary([[(0, float("nan"))]], 10), 40003)
    expect_error(lambda: core.summary([[(0, float("inf"))]], 10), 40003)
    expect_error(lambda: core.summary([[(0, 1.0), (0, 2.0)]], 10), 40005)
    expect_error(lambda: core.summary([[(5, 1.0), (3, 2.0)]], 10), 40005)
    expect_error(lambda: core.summary([[(-1, 1.0)]], 10), 40004)
    expect_error(lambda: core.summary([[(1.5, 1.0)]], 10), 40004)
    expect_error(lambda: core.summary([[(True, 1.0)]], 10), 40004)
    expect_error(lambda: core.summary(cases.make("overflow")[0], 1000000), 40006)
    for bad in (True, "1000", 1000.0, None):
        try:
            core.summary(bs, bad)
        except TypeError:
            pass
        except ValueError:
            fail("区间 %r 应报 TypeError 而不是 ValueError" % (bad,))
        else:
            fail("区间 %r 未报错" % (bad,))
    verify(core.summary([], 1000), {"n": 0, "weight": 0.0, "buckets": 0,
                                   "peak": 0.0, "peak_at": -1}, "空输入")
    verify(core.summary([[], []], 1000), {"n": 0, "weight": 0.0, "buckets": 0,
                                         "peak": 0.0, "peak_at": -1}, "空批次")

    # 五、资源：单次调用峰值与缓冲复用
    bs, win = cases.make("bulk", 21, n=8192)
    core.summary(bs, win)
    core.reset_stats()
    core.summary(bs, win)
    if core.stats()["alloc"] != 0:
        fail("复算时又分配了 %d 次工作缓冲" % core.stats()["alloc"])
    if core.stats()["peak_bytes"] > PEAK_MAX:
        fail("自报峰值缓冲 %d 超过 %d" % (core.stats()["peak_bytes"], PEAK_MAX))
    _r, pk = peak_of(lambda: core.summary(bs, win))
    if pk > PEAK_MAX:
        fail("8192 事件单次调用峰值分配 %d 超过 %d" % (pk, PEAK_MAX))

    def scale_best(su, bu, small, big, ctrl, reps=4, rounds=3):
        """三档交替、关分代回收、只计本进程 CPU 时间；多轮取最好一轮的每单位耗时比。"""
        best = float("inf")
        for _round in range(rounds):
            gc.collect()
            gc.disable()
            try:
                small()
                big()
                ctrl()
                a = b = c = float("inf")
                for _ in range(reps):
                    t0 = time.process_time()
                    small()
                    dt = time.process_time() - t0
                    if 0.0 < dt < a:
                        a = dt
                    t0 = time.process_time()
                    big()
                    dt = time.process_time() - t0
                    if 0.0 < dt < b:
                        b = dt
                    t0 = time.process_time()
                    ctrl()
                    dt = time.process_time() - t0
                    if 0.0 < dt < c:
                        c = dt
            finally:
                gc.enable()
            if a <= 0.0 or b <= 0.0 or c <= 0.0:
                continue
            r = (b / a) * (su / bu) / max(1.0, c / a)
            if r < best:
                best = r
        return best

    # 六、规模：事件数放大 10 倍后每事件耗时基本不变
    small_bs, small_win = cases.make("bulk", 51, n=26214)
    big_bs, big_win = cases.make("bulk", 52, n=262144)
    ctrl_bs, ctrl_win = cases.make("bulk", 53, n=26214)
    r_scale = scale_best(26214, 262144,
                         lambda: core.summary(small_bs, small_win),
                         lambda: core.summary(big_bs, big_win),
                         lambda: core.summary(ctrl_bs, ctrl_win))
    if r_scale > SCALE_TOL_RATIO:
        fail("事件数放大 10 倍后每事件耗时比为 %.2f" % r_scale)

    # 七、并发：8 线程结果与单线程一致
    docs = []
    for case, seed in (("uniform", 31), ("bursty", 32), ("cancel", 33), ("tie", 34)):
        bs, win = cases.make(case, seed)
        docs.append((bs, win, cases.expected(bs, win)))
    errors = []
    barrier = threading.Barrier(8)

    def work(k):
        try:
            barrier.wait()
            for r in range(2):
                bs, win, exp = docs[(k + r) % len(docs)]
                verify(core.summary(bs, win), exp, "线程%d" % k)
        except SystemExit:
            errors.append("线程 %d 断言失败" % k)
        except Exception as e:  # noqa: BLE001
            errors.append("线程 %d 抛 %r" % (k, e))

    threads = [threading.Thread(target=work, args=(k,)) for k in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    if errors:
        fail("并发不一致: " + errors[0])
    for bs, win, exp in docs:
        verify(core.summary(bs, win), exp, "并发后复算")

    bench.main()
    print("OK ratewindow")
    sys.exit(0)


if __name__ == "__main__":
    main()
