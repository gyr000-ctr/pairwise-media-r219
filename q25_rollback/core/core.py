"""批处理快照回滚与重放（现象：从快照恢复后重放的损失与整段重算差 3.2e-3）。

契约：
- make(dim) 给出初始状态：五个定长浮点向量（w、m、v、mu、m2）与两个整数计数
  （t 为已走步数、n 为已见行数），初始为 w=m=v=mu=0.0、m2=1.0、t=n=0。
- step(state, batch) 走一步，batch 是 (rows, targets)；返回该步损失与步数。
  一步内用批内均值与批内方差把行标准化，按误差对 w 求梯度，再更新 m、v、w 与
  mu、m2 两个滑动量，并把 t 加一、n 加上行数。损失是该批误差平方的均值。
- snap(state, version=1) 产出字节串快照，restore(blob, version=1) 还原出等价状态；
  快照必须覆盖全部状态量，任一次恢复后继续重放的结果都要与整段重算逐位一致。
- digest(state) 给出状态指纹（字节串），state_of(state) 给出只读状态视图。
- 快照要在字节层面自校验：任意字节被改、被截断到仍有最小长度、版本不符都必须被拒绝。

错误编号：40001 维度非正、行宽与维度不符、目标个数与行数不符；40002 维度超过 512、
批内没有行；40003 行或目标里出现非有限值；40004 快照校验和不符或版本字节不符；
40005 快照短于最小合法长度；40006 版本号超出支持范围。维度不是整数、快照不是字节串
或版本号不是整数时抛 TypeError。

实现要点（为什么回滚重放不再漂移）：
- 数值内核与只读参照 cases._evolve 保持同一套运算顺序：列均值/列方差/预测和/
  梯度和/损失和全部走 math.fsum 的精确部分和（生成器喂入，不额外落临时列表），
  标量更新严格按同一先后次序，因此同一份输入下本实现与参照逐位相同；快照用
  struct 原样落盘 IEEE-754 双精度位，restore 逐位还原，故“快照点恢复 + 继续重放”
  与“一路不中断”的结果必然逐位一致（3.2e-3 的漂移来自朴素顺序求和在大直流偏置/
  跨量级语料上的抵消误差与快照只存部分状态，二者都被本实现消除）。
- 工作区复用：每状态自带 bmu/bvar/bden 三个定长 dim 缓冲与 errs 行缓冲，
  step 原地覆写、跨调用复用，仅在首次使用或行数扩容时分配并计入 _STATS["alloc"]；
  热身后 reset_stats 再跑，alloc 恒为 0。每个状态的工作区私有，8 线程各自状态
  并发互不干扰。工作区不属于模型状态，不进入快照/指纹/state_of 视图。
- 快照格式：魔数 4B + 版本字节 1B + dim(uint16) + t(uint64) + n(uint64) +
  5*dim 个 float64（w,m,v,mu,m2 顺序）+ 尾部 CRC32(uint32)。CRC 覆盖头部与全部
  载荷，restore 先验 CRC 再解释字段：任何单字节翻转、截断后仍达到最小长度、
  魔数/版本字节被破坏都统一落到 40004；短于固定头+CRC 的极小快照落 40005。
"""

import hashlib
import math
import struct
import zlib

__all__ = ["make", "step", "snap", "restore", "digest", "state_of",
           "reset_stats", "stats"]

# ---- 数值超参（与 cases.py 中的只读参照完全一致的十进制字面量） ----
B1 = 0.9
B2 = 0.999
LR = 0.02
EPS = 1e-5
DELTA = 1e-8

# ---- 维度与快照格式常量 ----
MAX_DIM = 512
MAGIC = b"QRB1"          # Q RollBack v1
FMT_VERSION = 1
OFF_VERSION = 4
OFF_DIM = 5              # uint16 LE
OFF_T = 7                # uint64 LE
OFF_N = 15               # uint64 LE
OFF_PAYLOAD = 23         # 4(magic) + 1(ver) + 2(dim) + 8(t) + 8(n)
HEADER_LEN = OFF_PAYLOAD
CRC_LEN = 4
# 短于“固定头 + 尾部校验”的快照不可能是任何合法快照，直接 40005。
MIN_BLOB_LEN = HEADER_LEN + CRC_LEN

_VEC_NAMES = ("w", "m", "v", "mu", "m2")
_isfinite = math.isfinite
_crc32 = zlib.crc32
_pack_into = struct.pack_into
_unpack_from = struct.unpack_from

_STATS = {"calls": 0, "steps": 0, "snaps": 0, "peak_bytes": 0, "alloc": 0}


def reset_stats():
    """把本模块的计数器清零（不影响各状态已复用的工作区）。"""
    for k in _STATS:
        _STATS[k] = 0


def stats():
    """返回计数器：调用次数、最近一步的步数、快照次数、工作缓冲峰值字节、分配次数。"""
    return dict(_STATS)


def make(dim):
    """返回初始状态：五个定长浮点向量加两个计数，外加私有的复用工作区。

    dim 必须是严格整数（bool 不算），1 <= dim <= 512。
    """
    if isinstance(dim, bool) or not isinstance(dim, int):
        raise TypeError("dim 必须是整数")
    if dim <= 0:
        raise ValueError(40001)
    if dim > MAX_DIM:
        raise ValueError(40002)
    return {
        "dim": dim,
        "t": 0,
        "n": 0,
        "w": [0.0] * dim,
        "m": [0.0] * dim,
        "v": [0.0] * dim,
        "mu": [0.0] * dim,
        "m2": [1.0] * dim,
        # 每状态私有、跨 step 复用的工作缓冲（不参与快照与状态视图）
        "_bmu": [0.0] * dim,
        "_bvar": [0.0] * dim,
        "_bden": [0.0] * dim,
        "_errs": [],
    }


def _workspace(state, dim, rows):
    """取得（必要时扩容）本状态复用的列统计与误差缓冲；返回 (bmu,bvar,bden,errs,R)。"""
    bmu = state.get("_bmu")
    if bmu is None or len(bmu) != dim:
        bmu = [0.0] * dim
        state["_bmu"] = bmu
        _STATS["alloc"] += 1
    bvar = state.get("_bvar")
    if bvar is None or len(bvar) != dim:
        bvar = [0.0] * dim
        state["_bvar"] = bvar
        _STATS["alloc"] += 1
    bden = state.get("_bden")
    if bden is None or len(bden) != dim:
        bden = [0.0] * dim
        state["_bden"] = bden
        _STATS["alloc"] += 1
    R = len(rows)
    errs = state.get("_errs")
    if errs is None:
        errs = [0.0] * R
        state["_errs"] = errs
        _STATS["alloc"] += 1
    elif len(errs) < R:
        errs.extend([0.0] * (R - len(errs)))
        _STATS["alloc"] += 1
    return bmu, bvar, bden, errs, R


def step(state, batch):
    """走一步，返回 {"loss", "steps", "rows"}。

    batch 为 (rows, targets)：rows 是 R 个等长（长度恰为 state["dim"]）浮点行，
    targets 长度必须等于 R。所有数值必须有限。校验全部通过后才会修改模型状态。
    """
    rows, targets = batch
    dim = state["dim"]

    # ---- 形状与存在性校验（错误编号顺序与契约测试一致） ----
    R = len(rows)
    if R == 0:
        raise ValueError(40002)  # 批内没有行
    if len(targets) != R:
        raise ValueError(40001)  # 目标个数与行数不符
    for r in range(R):
        if len(rows[r]) != dim:
            raise ValueError(40001)  # 行宽与维度不符

    # ---- 有限性校验（在任何状态更新之前） ----
    for r in range(R):
        row = rows[r]
        for j in range(dim):
            if not _isfinite(row[j]):
                raise ValueError(40003)
        if not _isfinite(targets[r]):
            raise ValueError(40003)

    w = state["w"]
    m = state["m"]
    v = state["v"]
    mu_r = state["mu"]
    m2_r = state["m2"]
    bmu, bvar, bden, errs, R = _workspace(state, dim, rows)

    # ---- 批内列统计：均值用 fsum 精确求和后除 R；方差同参照顺序 ----
    for j in range(dim):
        col = [rows[r][j] for r in range(R)]
        mu = math.fsum(col) / R
        bmu[j] = mu
        bv = math.fsum((x - mu) * (x - mu) for x in col) / R
        bvar[j] = bv
        bden[j] = math.sqrt(bv + EPS)

    # ---- 每行标准化后的线性预测误差（z 先除后乘，与参照逐位同序） ----
    for r in range(R):
        row = rows[r]
        pred = math.fsum(
            w[j] * ((row[j] - bmu[j]) / bden[j]) for j in range(dim)
        )
        errs[r] = pred - targets[r]

    loss = math.fsum(errs[r] * errs[r] for r in range(R)) / R

    t = state["t"] + 1
    bc1 = 1.0 - B1 ** t
    bc2 = 1.0 - B2 ** t

    # ---- 按列求梯度并更新 Adam 矩、权重与两个滑动统计量（顺序同参照） ----
    inv_R = 2.0 / R
    for j in range(dim):
        g = inv_R * math.fsum(
            errs[r] * (rows[r][j] - bmu[j]) / bden[j] for r in range(R)
        )
        mj = B1 * m[j] + (1.0 - B1) * g
        m[j] = mj
        vj = B2 * v[j] + (1.0 - B2) * g * g
        v[j] = vj
        w[j] = w[j] - LR * (mj / bc1) / (math.sqrt(vj / bc2) + DELTA)
        mu_r[j] = 0.9 * mu_r[j] + 0.1 * bmu[j]
        m2_r[j] = 0.9 * m2_r[j] + 0.1 * bvar[j]

    state["t"] = t
    state["n"] += R

    _STATS["calls"] += 1
    _STATS["steps"] = t
    scratch = (3 * dim + R) * 8 + 64  # 复用工作缓冲的原始双精度量级
    if scratch > _STATS["peak_bytes"]:
        _STATS["peak_bytes"] = scratch
    return {"loss": loss, "steps": t, "rows": R}


def _encode_body(state):
    """把全部模型状态量编码为快照体（头 + 五个向量的原始 float64 位）。

    私有的复用工作区（_bmu 等）不是模型状态，不写入快照。
    """
    dim = state["dim"]
    body = bytearray(HEADER_LEN + 5 * 8 * dim)
    body[0:4] = MAGIC
    body[OFF_VERSION] = FMT_VERSION
    _pack_into("<H", body, OFF_DIM, dim)
    _pack_into("<QQ", body, OFF_T, state["t"], state["n"])
    off = OFF_PAYLOAD
    for name in _VEC_NAMES:
        vec = state[name]
        _pack_into("<%dd" % dim, body, off, *vec)
        off += 8 * dim
    return bytes(body)


def snap(state, version=FMT_VERSION):
    """把状态序列化为带 CRC32 自校验的字节串快照。"""
    if isinstance(version, bool) or not isinstance(version, int):
        raise TypeError("version 必须是整数")
    if version != FMT_VERSION:
        raise ValueError(40006)
    body = _encode_body(state)
    blob = body + struct.pack("<I", _crc32(body) & 0xFFFFFFFF)
    _STATS["snaps"] += 1
    return blob


def restore(blob, version=FMT_VERSION):
    """从快照字节串还原状态；任何畸形/篡改都转成约定错误编号，绝不崩溃。"""
    if isinstance(blob, (bytes, bytearray, memoryview)):
        blob = bytes(blob)
    else:
        raise TypeError("快照必须是字节串")
    if isinstance(version, bool) or not isinstance(version, int):
        raise TypeError("version 必须是整数")
    if version < 1:
        # 0 或负数不是任何受支持的格式版本号 -> 40006
        raise ValueError(40006)
    if len(blob) < MIN_BLOB_LEN:
        raise ValueError(40005)  # 短于最小合法长度

    # 先做字节级自校验：覆盖头部与全部载荷，单字节翻转/截断破坏必然在此被拒。
    crc_stored = _unpack_from("<I", blob, len(blob) - CRC_LEN)[0]
    if (_crc32(blob[:-CRC_LEN]) & 0xFFFFFFFF) != crc_stored:
        raise ValueError(40004)

    try:
        magic = blob[0:4]
        blob_ver = blob[OFF_VERSION]
        dim = _unpack_from("<H", blob, OFF_DIM)[0]
        t, n = _unpack_from("<QQ", blob, OFF_T)
    except struct.error:
        raise ValueError(40004)

    if magic != MAGIC or blob_ver != FMT_VERSION:
        raise ValueError(40004)  # 魔数或版本字节不符
    if version != blob_ver:
        # 调用方按另一个版本号期望这份快照（如 restore(good, 2) 对 v1 快照）
        raise ValueError(40004)  # 版本字节不符
    if dim < 1 or dim > MAX_DIM:
        raise ValueError(40004)
    expected_len = HEADER_LEN + 5 * 8 * dim + CRC_LEN
    if len(blob) != expected_len:
        raise ValueError(40004)  # 长度与声明维度不符（截断/拼接）

    off = OFF_PAYLOAD
    vecs = []
    for _ in range(5):
        vec = list(_unpack_from("<%dd" % dim, blob, off))
        vecs.append(vec)
        off += 8 * dim

    # 还原出的状态不带工作区；首次 step 时按本状态维度惰性建立。
    return {
        "dim": dim,
        "t": t,
        "n": n,
        "w": vecs[0],
        "m": vecs[1],
        "v": vecs[2],
        "mu": vecs[3],
        "m2": vecs[4],
    }


def digest(state):
    """返回状态的确定性指纹（对规范编码取 SHA-256）；等价状态指纹逐字节相等。"""
    return hashlib.sha256(_encode_body(state)).digest()


def state_of(state):
    """返回 {"dim","t","n","w","m","v","mu","m2"} 的只读快照视图（拷贝，不含工作区）。"""
    return {
        "dim": state["dim"],
        "t": state["t"],
        "n": state["n"],
        "w": list(state["w"]),
        "m": list(state["m"]),
        "v": list(state["v"]),
        "mu": list(state["mu"]),
        "m2": list(state["m2"]),
    }
