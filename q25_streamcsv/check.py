"""公开检查：只断切分等价、错误编号、资源与规模稳定性。

精确期望与更长文本在验收侧另有一套；改动本文件的断言或阈值即视为对应约束未完成。
"""
import gc
import sys
import threading
import time
import tracemalloc

import bench
import cases
import core

PEAK_MAX = 4096
SCALE_TOL = 0.90
SCALE_TOL_RATIO = 1.10
CAP = cases.CAP


def fail(msg):
    print("FAIL %s" % msg)
    sys.exit(1)


def collect(data, mode="whole", seed=7, k=8):
    got = []
    core.parse(cases.split(data, mode, seed, k), got.append)
    return got


def digest_of(recs):
    h = 0
    for rec in recs:
        h = (h * 1000003 + len(rec)) & 0xFFFFFFFF
        for f in rec:
            h = (h * 31 + len(f)) & 0xFFFFFFFF
    return h


def peak_of(fn):
    tracemalloc.start()
    tracemalloc.reset_peak()
    r = fn()
    _cur, pk = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return r, pk


def expect_error(text, code, modes=("whole", "one")):
    data = text.encode("ascii") if isinstance(text, str) else text
    for mode in modes:
        got = []
        try:
            core.parse(cases.split(data, mode, 3, 4), got.append)
        except ValueError as e:
            if not e.args or e.args[0] != code:
                fail("错误编号 %r 期望 %d（%s/%s）" % (e.args[:1], code, text[:20], mode))
        except Exception as e:  # noqa: BLE001
            fail("抛了 %r 期望 ValueError(%d)" % (type(e).__name__, code))
        else:
            fail("畸形文本未报错：%r" % (text[:20],))


def main():
    # 一、切分矩阵：整段 / 逐字节 / 随机切，且与两条参照一致
    for case in cases.PUBLIC:
        text = cases.make(case, 11)
        data = text.encode("ascii")
        exp = cases.expected(text)
        if cases.baseline_records(text) != exp:
            fail("%s 两条参照对不上" % case)
        for mode in ("whole", "one"):
            got = collect(data, mode)
            if got != exp:
                fail("%s/%s 记录与参照不一致（%d vs %d 条）" % (case, mode, len(got), len(exp)))
        for seed in (1, 2, 5, 41):
            got = collect(data, "random", seed=seed, k=seed + 3)
            if got != exp:
                fail("%s/random%d 记录与参照不一致" % (case, seed))

    # 二、任意切点：短文本枚举全部两个切点
    text = cases.make("blank", 7)
    data = text.encode("ascii")
    exp = cases.expected(text)
    n = len(data)
    for i in range(n + 1):
        for j in range(i, n + 1):
            got = []
            core.parse([data[:i], data[i:j], data[j:]], got.append)
            if got != exp:
                fail("切点 (%d,%d) 记录与参照不一致" % (i, j))
    # 随机 1000 组切分
    text = cases.make("mixed", 71)[:120]
    data = text.encode("ascii")
    exp = cases.expected(text)
    for seed in range(1000):
        got = collect(data, "random", seed=seed, k=(seed % 17) + 2)
        if got != exp:
            fail("随机切分 seed=%d 记录与参照不一致" % seed)

    # 三、规模矩阵 4 KB / 1 MB / 4 MB：内存、分配、吞吐
    rates = {}

    def make_emitter(exp):
        rows = [0]
        fields = [0]
        h = [0]

        def emit(rec):
            rows[0] += 1
            fields[0] += len(rec)
            acc = h[0]
            acc = (acc * 1000003 + len(rec)) & 0xFFFFFFFF
            for f in rec:
                acc = (acc * 31 + len(f)) & 0xFFFFFFFF
            h[0] = acc

        return rows, fields, h, emit

    def tier(nbytes, passes, with_peak):
        text = cases.make("bulk", 21, n=nbytes)
        data = text.encode("ascii")
        exp = cases.expected(text)
        rows, fields, h, emit = make_emitter(exp)
        core.parse([data], emit)
        core.reset_stats()
        rows[0] = fields[0] = h[0] = 0
        info = core.parse([data], emit)
        st = core.stats()
        if st["alloc"] != 0:
            fail("%d 字节输入复算时又分配了 %d 次字段缓冲" % (nbytes, st["alloc"]))
        if st["peak_bytes"] > PEAK_MAX:
            fail("自报峰值缓冲 %d 超过 %d" % (st["peak_bytes"], PEAK_MAX))
        if (rows[0], fields[0], h[0]) != (len(exp), sum(len(r) for r in exp), digest_of(exp)):
            fail("%d 字节输入记录数或字段内容与参照不一致（%d/%d）"
                 % (nbytes, rows[0], len(exp)))
        if info["rows"] != len(exp) or st["rows"] != len(exp):
            fail("%d 字节输入自报行数不对" % nbytes)
        if with_peak:
            _r, pk = peak_of(lambda: core.parse([data], emit))
            if pk > PEAK_MAX:
                fail("%d 字节输入单次调用峰值分配 %d 超过 %d" % (nbytes, pk, PEAK_MAX))
        best = 0.0
        for _ in range(passes):
            t0 = time.perf_counter()
            core.parse([data], emit)
            dt = time.perf_counter() - t0
            if dt <= 0.0:
                dt = 1e-9
            best = max(best, len(data) / dt)
        rates[nbytes] = best

    tier(4096, 3, True)
    tier(1 << 20, 2, True)
    tier(4 << 20, 1, False)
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

    # 规模放大 10 倍：两档小文本 + 一档大文本，交替计时，同规模对照扣除机器噪声
    small_text = cases.make("bulk", 41, n=100000)
    big_text = cases.make("bulk", 42, n=1000000)
    ctrl_text = cases.make("bulk", 43, n=100000)
    small_data = small_text.encode("ascii")
    big_data = big_text.encode("ascii")
    ctrl_data = ctrl_text.encode("ascii")
    _r1, _f1, _h1, e_small = make_emitter(cases.expected(small_text))
    _r2, _f2, _h2, e_big = make_emitter(cases.expected(big_text))
    _r3, _f3, _h3, e_ctrl = make_emitter(cases.expected(ctrl_text))
    r_scale = scale_best(len(small_data), len(big_data),
                         lambda: core.parse([small_data], e_small),
                         lambda: core.parse([big_data], e_big),
                         lambda: core.parse([ctrl_data], e_ctrl))
    if r_scale > SCALE_TOL_RATIO:
        fail("文本放大 10 倍后每字节耗时比为 %.2f" % r_scale)

    # 四、畸形矩阵：错误编号精确，坏文本之后整段仍可解析
    for name in ("unterminated", "unterminated_escaped", "midquote", "afterquote",
                 "toolong", "nul"):
        text, code = cases.malformed(name)
        expect_error(text, code)
    good = cases.make("plain", 13)
    for name in ("unterminated", "afterquote", "nul"):
        text, code = cases.malformed(name)
        lines = good.splitlines(keepends=True)
        mixed = "".join(lines[:max(1, len(lines) // 2)]) + text
        expect_error(mixed, code, modes=("whole",))
    for name in ("unterminated", "afterquote"):
        text, code = cases.malformed(name)
        got = []
        try:
            core.parse([good.encode("ascii"), text.encode("ascii")], got.append)
        except ValueError as e:
            if not e.args or e.args[0] != code:
                fail("拼接文本错误编号 %r 期望 %d" % (e.args[:1], code))
        else:
            fail("拼接文本未报错")
        after = collect(good.encode("ascii"))
        if after != cases.expected(good):
            fail("报错之后的整段解析结果不对")
    try:
        core.parse([b"a,b\n"], None)
    except TypeError:
        pass
    except Exception as e:  # noqa: BLE001
        fail("非可调用的接收者抛了 %r 期望 TypeError" % (type(e).__name__,))
    else:
        fail("非可调用的接收者未报错")

    # 五、并发：8 线程结果与单线程一致
    docs = []
    for case, seed in (("plain", 31), ("quoted", 32), ("mixed", 33), ("wide", 34)):
        text = cases.make(case, seed)
        docs.append((text.encode("ascii"), cases.expected(text)))
    errors = []
    barrier = threading.Barrier(8)

    def work(k):
        try:
            barrier.wait()
            for r in range(2):
                data, exp = docs[(k + r) % len(docs)]
                if collect(data, "random", seed=k + 5, k=9) != exp:
                    raise AssertionError("线程 %d 记录与参照不一致" % k)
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
    print("OK streamcsv")
    sys.exit(0)


if __name__ == "__main__":
    main()
