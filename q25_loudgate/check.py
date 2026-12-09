"""公开检查：只断契约、错误编号、资源与规模稳定性。

精确期望与隐藏构造在验收侧另有一套；改动本文件的断言或阈值即视为对应约束未完成。
"""
import gc
import math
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
getcontext().prec = 60


def fail(msg):
    print("FAIL %s" % msg)
    sys.exit(1)


def close(a, b):
    a = float(a)
    b = float(b)
    if a != a and b != b:
        return True
    return abs(a - b) <= REL * max(abs(a), abs(b), 1e-300)


def verify(got, exp, tag):
    if not isinstance(got, dict):
        fail("%s 返回值不是字典" % tag)
    for k in ("blocks", "kept"):
        if got.get(k) != exp[k]:
            fail("%s %s=%r 期望 %r" % (tag, k, got.get(k), exp[k]))
    for k in ("energy", "lufs", "rough"):
        if not close(got.get(k, float("nan")), exp[k]):
            fail("%s %s=%r 期望 %r" % (tag, k, got.get(k), exp[k]))


def high_precision(chunks, block):
    """高精度参照：用十进制精确累加块内平方和与偏差平方和。"""
    flat = cases.flat(chunks)
    nb = len(flat) // block
    if nb == 0:
        raise ValueError(40005 if len(flat) == 0 else 40006)
    en = []
    ro = []
    for k in range(nb):
        seg = [Decimal(float(flat[k * block + i])) for i in range(block)]
        mu = float(math.fsum([float(flat[k * block + i]) for i in range(block)]) / block)
        sq = Decimal(0)
        dv = Decimal(0)
        m = Decimal(mu)
        for x in seg:
            sq += x * x
            g = x - m
            dv += g * g
        en.append(float(sq / block))
        ro.append(float(dv / block))
    passed = [i for i in range(nb) if en[i] >= cases.ABS_GATE]
    if not passed:
        raise ValueError(40005)
    lim = math.fsum([en[i] for i in passed]) / len(passed) / 10.0
    keep = [i for i in passed if en[i] > lim]
    if not keep:
        raise ValueError(40005)
    energy = math.fsum([en[i] for i in keep]) / len(keep)
    return {"blocks": nb, "kept": len(keep), "energy": energy,
            "lufs": -0.691 + 10.0 * math.log10(energy),
            "rough": math.fsum([ro[i] for i in keep]) / len(keep)}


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
    # 一、切分矩阵：整块 / 逐采样 / 随机切 1000 组
    for case in ("speech", "dc", "sub", "mixed"):
        chunks, B = cases.make(case, 7)
        exp = cases.expected(chunks, B)
        verify(core.measure(chunks, B), exp, case)
        for mode in ("whole", "one"):
            verify(core.measure(cases.split(chunks, mode), B), exp, "%s/%s" % (case, mode))
        for seed in (1, 2, 3, 29):
            verify(core.measure(cases.split(chunks, "random", seed=seed, k=seed + 2), B),
                   exp, "%s/random%d" % (case, seed))
        verify(core.measure(chunks, B), high_precision(chunks, B), case + "/hp")
    small, B = cases.make("mixed", 71)
    small = small[:40]
    exp = cases.expected(small, B)
    for seed in range(1000):
        verify(core.measure(cases.split(small, "random", seed=seed, k=(seed % 23) + 2), B),
               exp, "随机切分 seed=%d" % seed)

    # 二、精度矩阵：大直流偏置、次正规平方
    for case in ("dc", "sub"):
        chunks, B = cases.make(case, 13)
        hp = high_precision(chunks, B)
        verify(core.measure(chunks, B), hp, case + "/hp13")
        verify(core.measure(cases.split(chunks, "one"), B), hp, case + "/one")

    # 三、错误编号
    good, B = cases.make("mixed", 5)
    expect_error(lambda: core.measure(good, 0), 40001)
    expect_error(lambda: core.measure(good, -7), 40001)
    expect_error(lambda: core.measure(good, 257), 40002)
    expect_error(lambda: core.measure(good, 4096), 40002)
    expect_error(lambda: core.measure([cases._arr([1.0, float("nan"), 2.0])], 3), 40003)
    expect_error(lambda: core.measure([cases._arr([1.0, float("inf"), 2.0])], 3), 40004)
    expect_error(lambda: core.measure([cases._arr([1.0, float("-inf"), 2.0])], 3), 40004)
    expect_error(lambda: core.measure([], 64), 40005)
    expect_error(lambda: core.measure(cases.make("silence", 5)[0], 64), 40005)
    expect_error(lambda: core.measure(cases.make("short", 5)[0], 64), 40006)
    for bad in (True, "64", 6.5, None):
        try:
            core.measure(good, bad)
        except TypeError:
            pass
        except ValueError:
            fail("块长 %r 应报 TypeError 而不是 ValueError" % (bad,))
        else:
            fail("块长 %r 未报错" % (bad,))
    try:
        core.measure([cases._arr([1.0, "x", 3.0])], 3)
    except TypeError:
        pass
    except Exception as e:  # noqa: BLE001
        fail("非数值采样抛了 %r 期望 TypeError" % (type(e).__name__,))
    else:
        fail("非数值采样未报错")

    # 四、规模矩阵 4 KB / 1 MB / 4 MB：内存、分配与吞吐
    for nbytes in (4096, 40000, 400000, 1 << 20, 4 << 20):
        nsamp = nbytes // 8
        chunks, B = cases.make("bulk", 21, n=nsamp, block=64)
        core.measure(chunks, B)
        core.reset_stats()
        core.measure(chunks, B)
        st = core.stats()
        if st["alloc"] != 0:
            fail("%d 字节输入复算时又分配了 %d 次工作缓冲" % (nbytes, st["alloc"]))
        if st["peak_bytes"] > PEAK_MAX:
            fail("自报峰值缓冲 %d 超过 %d" % (st["peak_bytes"], PEAK_MAX))
        if nbytes <= (1 << 20):
            verify(core.measure(chunks, B), cases.expected(chunks, B), "scale%d" % nbytes)
        _r, pk = peak_of(lambda: core.measure(chunks, B))
        if pk > PEAK_MAX:
            fail("%d 字节输入单次调用峰值分配 %d 超过 %d" % (nbytes, pk, PEAK_MAX))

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

    # 规模放大 10 倍：两档小规模 + 一档大规模，交替计时，同规模对照扣除机器噪声
    small_n = 40000 // 8
    big_n = 400000 // 8
    sc, sb = cases.make("bulk", 21, n=small_n, block=64)
    bc, bb = cases.make("bulk", 21, n=big_n, block=64)
    cc, cb = cases.make("bulk", 22, n=small_n, block=64)
    r_scale = scale_best(small_n, big_n,
                         lambda: core.measure(sc, sb),
                         lambda: core.measure(bc, bb),
                         lambda: core.measure(cc, cb))
    if r_scale > SCALE_TOL_RATIO:
        fail("规模放大 10 倍后每采样耗时比为 %.2f" % r_scale)

    # 五、并发：8 线程结果与单线程一致
    docs = []
    for case, seed in (("speech", 31), ("dc", 32), ("sub", 33), ("mixed", 34)):
        chunks, B = cases.make(case, seed)
        docs.append((chunks, B, cases.expected(chunks, B)))
    errors = []
    barrier = threading.Barrier(8)

    def work(k):
        try:
            barrier.wait()
            for r in range(2):
                chunks, B, exp = docs[(k + r) % len(docs)]
                verify(core.measure(chunks, B), exp, "线程%d" % k)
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
    for chunks, B, exp in docs:
        verify(core.measure(chunks, B), exp, "并发后复算")

    bench.main()
    print("OK loudgate")
    sys.exit(0)


if __name__ == "__main__":
    main()
