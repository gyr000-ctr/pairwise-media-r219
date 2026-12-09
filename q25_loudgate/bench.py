import time

import cases
import core


def main():
    for case in ("speech", "dc", "sub", "mixed"):
        chunks, B = cases.make(case, 11)
        core.reset_stats()
        t0 = time.perf_counter()
        got = core.measure(chunks, B)
        dt = (time.perf_counter() - t0) * 1e3
        st = core.stats()
        print("case=%s block=%d blocks=%d kept=%d alloc=%d peak=%d ms=%.3f "
              "energy=%.9g rough=%.9g"
              % (case, B, got["blocks"], got["kept"], st["alloc"],
                 st["peak_bytes"], dt, got["energy"], got["rough"]))
    chunks, B = cases.make("bulk", 12, n=262144)
    core.reset_stats()
    t0 = time.perf_counter()
    core.measure(chunks, B)
    dt = time.perf_counter() - t0
    rate = 262144 / dt if dt > 0 else 0.0
    print("bulk samples=262144 samples_per_s=%.0f" % rate)
    print("done")


if __name__ == "__main__":
    main()
