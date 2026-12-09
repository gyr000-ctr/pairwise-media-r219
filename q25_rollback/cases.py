"""批处理语料与只读参照（种子生成，验收侧另有未公开的规模与病态构造）。

一个批次是 (rows, targets)；rows 是等长浮点行。expected_losses / expected_state 是
独立实现：批内均值用平移后求和，方差与梯度按列累加，与主实现的遍历顺序不同。
"""
import math
import random

B1 = 0.9
B2 = 0.999
LR = 0.02
EPS = 1e-5
DELTA = 1e-8
PUBLIC = ("small", "offset", "wide", "scale", "single", "empty", "shape")


def batches(case="small", seed=7, steps=None):
    """返回 (dim, 批次列表)。"""
    rnd = random.Random(seed)
    if case == "empty":
        return 4, []
    if case == "shape":
        return 4, [([[0.1, 0.2, 0.3, 0.4, 0.5]], [0.7])]
    if case == "single":
        rows = [[rnd.uniform(-1.0, 1.0) for _ in range(3)]]
        return 3, [(rows, [rnd.uniform(-1.0, 1.0)])]
    if case == "small":
        dim, R, K = 4, 4, steps or 12
        base = 1.0
    elif case == "offset":
        dim, R, K = 6, 3, steps or 10
        base = 0.0
    elif case == "wide":
        dim, R, K = 32, 4, steps or 6
        base = 1.0
    elif case == "scale":
        dim, R, K = 8, 3, steps or 8
        base = 0.0
    elif case == "bulk":
        dim, R, K = 8, 4, steps or 200
        base = 1.0
    else:
        raise ValueError(case)
    out = []
    for _k in range(K):
        rows = []
        for _r in range(R):
            if case == "offset":
                rows.append([1e6 + 1e-3 * rnd.uniform(-1.0, 1.0) for _ in range(dim)])
            elif case == "scale":
                rows.append([rnd.choice((1e150, -1e150, 1e-150, -1e-150))
                             for _ in range(dim)])
            else:
                rows.append([base * rnd.uniform(-1.0, 1.0) for _ in range(dim)])
        out.append((rows, [rnd.uniform(-1.0, 1.0) for _ in range(R)]))
    return dim, out


def _fresh(dim):
    return {"dim": dim, "t": 0, "n": 0,
            "w": [0.0] * dim, "m": [0.0] * dim, "v": [0.0] * dim,
            "mu": [0.0] * dim, "m2": [1.0] * dim}


def _evolve(dim, batches, keep):
    st = _fresh(dim)
    w, m, v = st["w"], st["m"], st["v"]
    mu_r, m2_r = st["mu"], st["m2"]
    out = []
    for rows, targets in batches:
        R = len(rows)
        bmu = []
        bvar = []
        for j in range(dim):
            col = [rows[r][j] for r in range(R)]
            mu = math.fsum(col) / R
            bmu.append(mu)
            bvar.append(math.fsum([(x - mu) * (x - mu) for x in col]) / R)
        bden = [math.sqrt(x + EPS) for x in bvar]
        errs = []
        for r in range(R):
            z = [(rows[r][j] - bmu[j]) / bden[j] for j in range(dim)]
            errs.append(math.fsum([w[j] * z[j] for j in range(dim)]) - targets[r])
        out.append(math.fsum([e * e for e in errs]) / R)
        t = st["t"] + 1
        bc1 = 1.0 - B1 ** t
        bc2 = 1.0 - B2 ** t
        for j in range(dim):
            g = 2.0 / R * math.fsum([errs[r] * (rows[r][j] - bmu[j]) / bden[j]
                                    for r in range(R)])
            m[j] = B1 * m[j] + (1.0 - B1) * g
            v[j] = B2 * v[j] + (1.0 - B2) * g * g
            w[j] = w[j] - LR * (m[j] / bc1) / (math.sqrt(v[j] / bc2) + DELTA)
            mu_r[j] = 0.9 * mu_r[j] + 0.1 * bmu[j]
            m2_r[j] = 0.9 * m2_r[j] + 0.1 * bvar[j]
        st["t"] = t
        st["n"] += R
    return st, out


def expected_losses(dim, batches):
    return _evolve(dim, batches, False)[1]


def expected_state(dim, batches):
    return _evolve(dim, batches, True)[0]


def baseline_replay(dim, batches):
    """只读参照：每步都从头重算到当前步（正确但极慢），返回逐步损失。"""
    out = []
    for k in range(len(batches)):
        st = _fresh(dim)
        w, m, v = st["w"], st["m"], st["v"]
        for rows, targets in batches[:k + 1]:
            R = len(rows)
            bmu = []
            bvar = []
            for j in range(dim):
                s = 0.0
                for r in range(R):
                    s = s + rows[r][j]
                mu = s / R
                bmu.append(mu)
                d = 0.0
                for r in range(R):
                    d = d + (rows[r][j] - mu) * (rows[r][j] - mu)
                bvar.append(d / R)
            bden = [math.sqrt(x + EPS) for x in bvar]
            errs = []
            for r in range(R):
                p = 0.0
                for j in range(dim):
                    p = p + w[j] * (rows[r][j] - bmu[j]) / bden[j]
                errs.append(p - targets[r])
            t = st["t"] + 1
            bc1 = 1.0 - B1 ** t
            bc2 = 1.0 - B2 ** t
            for j in range(dim):
                g = 0.0
                for r in range(R):
                    g = g + errs[r] * (rows[r][j] - bmu[j]) / bden[j]
                g = 2.0 / R * g
                m[j] = B1 * m[j] + (1.0 - B1) * g
                v[j] = B2 * v[j] + (1.0 - B2) * g * g
                w[j] = w[j] - LR * (m[j] / bc1) / (math.sqrt(v[j] / bc2) + DELTA)
            st["t"] = t
            st["n"] += R
        s2 = 0.0
        for e in errs:
            s2 = s2 + e * e
        out.append(s2 / R)
    return out
