"""公开检查：只断契约、错误编号、资源与规模稳定性。

精确期望与隐藏构造在验收侧另有一套；改动本文件的断言或阈值即视为对应约束未完成。
"""
import gc
import sys
import threading
import time
import tracemalloc

import bench
import cases
import core

REL = 1e-12
PEAK_MAX = 4096
SCALE_TOL = 0.90
SCALE_TOL_RATIO = 1.10


def fail(msg):
    print("FAIL %s" % msg)
    sys.exit(1)


def close(a, b):
    a = float(a)
    b = float(b)
    if a != a and b != b:
        return True
    return abs(a - b) <= REL * max(abs(a), abs(b), 1e-300)


def run(dim, batches):
    st = core.make(dim)
    losses = []
    for batch in batches:
        losses.append(core.step(st, batch)["loss"])
    return st, losses


def verify_losses(got, exp, tag):
    if len(got) != len(exp):
        fail("%s 步数 %d != %d" % (tag, len(got), len(exp)))
    for k, (a, b) in enumerate(zip(got, exp)):
        if not close(a, b):
            fail("%s 第 %d 步损失 %r != %r" % (tag, k, a, b))


def verify_state(got, exp, tag):
    if got["dim"] != exp["dim"]:
        fail("%s 维度 %r != %r" % (tag, got["dim"], exp["dim"]))
    if got["t"] != exp["t"] or got["n"] != exp["n"]:
        fail("%s 计数 %r/%r != %r/%r" % (tag, got["t"], got["n"], exp["t"], exp["n"]))
    for name in ("w", "m", "v", "mu", "m2"):
        a = list(got[name])
        b = exp[name]
        if len(a) != len(b):
            fail("%s %s 长度 %d != %d" % (tag, name, len(a), len(b)))
        for i, (x, y) in enumerate(zip(a, b)):
            if not close(x, y):
                fail("%s %s[%d] %r != %r" % (tag, name, i, x, y))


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
    # 一、整段重算与两条参照
    for case in ("small", "offset", "wide", "scale", "single"):
        dim, batches = cases.batches(case, 7)
        st, losses = run(dim, batches)
        verify_losses(losses, cases.expected_losses(dim, batches), case)
        verify_state(core.state_of(st), cases.expected_state(dim, batches), case + "/态")
    dim, batches = cases.batches("small", 21)
    verify_losses(cases.baseline_replay(dim, batches),
                  cases.expected_losses(dim, batches), "只读参照")

    # 二、回滚矩阵：每个步点取快照，恢复后重放必须逐位复现
    for case, seed in (("small", 31), ("offset", 32), ("wide", 33), ("scale", 34)):
        dim, batches = cases.batches(case, seed)
        st = core.make(dim)
        snaps = [core.snap(st)]
        digs = [core.digest(st)]
        losses = []
        for batch in batches:
            losses.append(core.step(st, batch)["loss"])
            snaps.append(core.snap(st))
            digs.append(core.digest(st))
        final = core.digest(st)
        for k in range(len(snaps)):
            back = core.restore(snaps[k])
            if core.digest(back) != digs[k]:
                fail("%s 第 %d 步快照恢复后状态不对" % (case, k))
            tail = []
            for batch in batches[k:]:
                tail.append(core.step(back, batch)["loss"])
            for i, (a, b) in enumerate(zip(tail, losses[k:])):
                if a != b:
                    fail("%s 从第 %d 步重放第 %d 步损失 %r != 整段重算 %r"
                         % (case, k, i, a, b))
            if core.digest(back) != final:
                fail("%s 从第 %d 步重放后状态与整段重算不一致" % (case, k))
        back = core.restore(snaps[0])
        core.step(back, batches[1])
        if core.digest(core.restore(snaps[0])) != digs[0]:
            fail("%s 恢复出的状态被就地修改后污染了下一份" % case)
        if core.digest(st) != final:
            fail("%s 回滚重放影响了原状态" % case)

    # 三、精度矩阵：大直流偏置、跨 1e±150 量级
    for case in ("offset", "scale"):
        dim, batches = cases.batches(case, 13)
        st, losses = run(dim, batches)
        verify_losses(losses, cases.expected_losses(dim, batches), case + "/精度")
        verify_state(core.state_of(st), cases.expected_state(dim, batches), case + "/精度态")

    # 四、畸形构造：错误编号
    dim, batches = cases.batches("small", 5)
    st, _l = run(dim, batches)
    good = core.snap(st)
    expect_error(lambda: core.make(0), 40001)
    expect_error(lambda: core.make(-4), 40001)
    expect_error(lambda: core.make(513), 40002)
    expect_error(lambda: core.step(core.make(4), ([], [])), 40002)
    expect_error(lambda: core.step(core.make(4), ([[1.0, 2.0, 3.0]], [1.0])), 40001)
    expect_error(lambda: core.step(core.make(4), ([[1.0, 2.0, 3.0, 4.0]], [])), 40001)
    expect_error(lambda: core.step(core.make(4), ([[1.0, 2.0, 3.0, float("nan")]], [1.0])),
                 40003)
    expect_error(lambda: core.step(core.make(4), ([[1.0, 2.0, 3.0, 4.0]],
                                                 [float("inf")])), 40003)
    expect_error(lambda: core.restore(good[:-4]), 40004)
    expect_error(lambda: core.restore(good[:len(good) // 2]), 40004)
    expect_error(lambda: core.restore(b""), 40005)
    expect_error(lambda: core.restore(good[:8]), 40005)
    expect_error(lambda: core.restore(good, 2), 40004)
    for pos in range(len(good)):
        bad = bytearray(good)
        bad[pos] ^= 0x01
        expect_error(lambda b=bytes(bad): core.restore(b), 40004)
    expect_error(lambda: core.snap(st, 3), 40006)
    expect_error(lambda: core.restore(good, 0), 40006)
    for bad in ("8", None, 4.0, True):
        try:
            core.make(bad)
        except TypeError:
            pass
        except ValueError:
            fail("维度 %r 应报 TypeError" % (bad,))
        else:
            fail("维度 %r 未报错" % (bad,))

    # 五、资源：单步与恢复的峰值，工作缓冲跨调用复用
    dim, batches = cases.batches("wide", 5)
    st = core.make(dim)
    for batch in batches:
        core.step(st, batch)
    core.reset_stats()
    for batch in batches:
        core.step(st, batch)
    if core.stats()["alloc"] != 0:
        fail("单步过程分配了 %d 次工作缓冲" % core.stats()["alloc"])
    _r, pk = peak_of(lambda: core.step(st, batches[0]))
    if pk > PEAK_MAX:
        fail("单步峰值分配 %d 超过 %d" % (pk, PEAK_MAX))
    st2 = core.make(16)
    blob = core.snap(st2)
    _r, pk = peak_of(lambda: core.restore(blob))
    if pk > PEAK_MAX:
        fail("恢复峰值分配 %d 超过 %d" % (pk, PEAK_MAX))
    if len(blob) > PEAK_MAX:
        fail("快照 %d 字节超过 %d" % (len(blob), PEAK_MAX))

    # 六、稳定性：反复回滚重放不漂移
    dim, batches = cases.batches("bulk", 41)
    base = core.snap(core.make(dim))
    first_pk = None
    for _ in range(3):
        _r, pk = peak_of(lambda: [core.step(core.restore(base), b) for b in batches[:20]])
        if first_pk is None:
            first_pk = pk
    for _ in range(5):
        back = core.restore(base)
        for batch in batches[:20]:
            core.step(back, batch)
    _r, pk2 = peak_of(lambda: [core.step(core.restore(base), b) for b in batches[:20]])
    if first_pk and pk2 > first_pk * 1.05 + 512:
        fail("反复回滚重放后单轮峰值从 %d 涨到 %d" % (first_pk, pk2))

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

    # 七、规模：步数放大 10 倍后每步耗时基本不变
    dim, small_bt = cases.batches("bulk", 51, steps=500)
    _d2, big_bt = cases.batches("bulk", 51, steps=5000)
    _d3, ctrl_bt = cases.batches("bulk", 52, steps=500)

    def run_steps(bt):
        st = core.make(dim)
        for batch in bt:
            core.step(st, batch)

    r_scale = scale_best(len(small_bt), len(big_bt),
                         lambda: run_steps(small_bt),
                         lambda: run_steps(big_bt),
                         lambda: run_steps(ctrl_bt))
    if r_scale > SCALE_TOL_RATIO:
        fail("步数放大 10 倍后每步耗时比为 %.2f" % r_scale)

    # 八、并发：8 线程各自状态，结果与单线程一致
    docs = []
    for seed in (61, 62, 63, 64):
        dim, bt = cases.batches("small", seed)
        docs.append((dim, bt, cases.expected_losses(dim, bt)))
    errors = []
    barrier = threading.Barrier(8)

    def work(k):
        try:
            barrier.wait()
            for r in range(2):
                dim, bt, exp = docs[(k + r) % len(docs)]
                _st, losses = run(dim, bt)
                verify_losses(losses, exp, "线程%d" % k)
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

    bench.main()
    print("OK rollback")
    sys.exit(0)


if __name__ == "__main__":
    main()
