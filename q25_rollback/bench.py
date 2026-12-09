import time

import cases
import core


def run(dim, batches):
    st = core.make(dim)
    losses = []
    for batch in batches:
        losses.append(core.step(st, batch)["loss"])
    return st, losses


def main():
    for case in ("small", "offset", "wide", "scale", "single"):
        dim, batches = cases.batches(case, 11)
        core.reset_stats()
        t0 = time.perf_counter()
        st, losses = run(dim, batches)
        dt = (time.perf_counter() - t0) * 1e3
        blob = core.snap(st)
        back = core.restore(blob)
        same = core.digest(back) == core.digest(st)
        print("case=%s dim=%d steps=%d ms=%.3f last=%.9g snap=%d replay_same=%s"
              % (case, dim, len(batches), dt, losses[-1] if losses else 0.0,
                 len(blob), same))
    dim, batches = cases.batches("bulk", 12)
    best = 0.0
    for _ in range(3):
        st = core.make(dim)
        t0 = time.perf_counter()
        for batch in batches:
            core.step(st, batch)
        dt = time.perf_counter() - t0
        if dt > 0:
            best = max(best, len(batches) / dt)
    blob = core.snap(st)
    t0 = time.perf_counter()
    core.restore(blob)
    dt = time.perf_counter() - t0
    print("bulk steps=%d steps_per_s=%.0f snap=%d restore_ms=%.4f"
          % (len(batches), best, len(blob), dt * 1e3))
    print("done")


if __name__ == "__main__":
    main()
