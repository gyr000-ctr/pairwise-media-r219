import time

import cases
import core


def count(data, mode="whole", seed=7, k=8):
    rows = [0]
    fields = [0]

    def emit(rec):
        rows[0] += 1
        fields[0] += len(rec)

    core.reset_stats()
    t0 = time.perf_counter()
    info = core.parse(cases.split(data, mode, seed, k), emit)
    dt = time.perf_counter() - t0
    return rows[0], fields[0], info, dt


def main():
    for case in ("plain", "quoted", "mixed", "wide"):
        text = cases.make(case, 11)
        data = text.encode("ascii")
        rows, fields, info, dt = count(data)
        st = core.stats()
        print("case=%s bytes=%d rows=%d fields=%d alloc=%d peak=%d ms=%.3f"
              % (case, len(data), rows, fields, st["alloc"], st["peak_bytes"],
                 dt * 1e3))
    best = {}
    for label, n in (("1mb", 1 << 20), ("4mb", 4 << 20)):
        data = cases.make("bulk", 12, n=n).encode("ascii")
        for _ in range(2):
            rows, fields, info, dt = count(data)
        rate = len(data) / dt if dt > 0 else 0.0
        best[label] = rate
        print("bulk %s bytes=%d rows=%d rate_bps=%.0f" % (label, len(data), rows, rate))
    print("ratio=%.2f" % (best["4mb"] / best["1mb"] if best["1mb"] else 0.0))
    print("done")


if __name__ == "__main__":
    main()
