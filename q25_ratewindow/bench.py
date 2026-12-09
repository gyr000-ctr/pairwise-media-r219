import time

import cases
import core


def main():
    for case in ("uniform", "bursty", "sparse", "tie", "cancel"):
        bs, win = cases.make(case, 11)
        core.reset_stats()
        t0 = time.perf_counter()
        got = core.summary(bs, win)
        dt = (time.perf_counter() - t0) * 1e3
        st = core.stats()
        print("case=%s window=%d n=%d buckets=%d alloc=%d peak_bytes=%d ms=%.4f "
              "weight=%.9g peak=%.9g at=%d"
              % (case, win, got["n"], got["buckets"], st["alloc"], st["peak_bytes"],
                 dt, got["weight"], got["peak"], got["peak_at"]))
    best = {}
    for n in (26214, 262144):
        bs, win = cases.make("bulk", 12, n=n)
        for _ in range(2):
            t0 = time.perf_counter()
            core.summary(bs, win)
            dt = time.perf_counter() - t0
        rate = n / dt if dt > 0 else 0.0
        best[n] = rate
        print("bulk n=%d events_per_s=%.0f" % (n, rate))
    print("ratio=%.2f" % (best[262144] / best[26214] if best[26214] else 0.0))
    print("done")


if __name__ == "__main__":
    main()
