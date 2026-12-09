# 约束对照表

每条约束都要在下面填一行：约束原文、落到哪个改动点、覆盖测试、测量命令、原始输出片段。
填不出来的行等于该约束未完成；改动检查脚本里的断言或阈值同样视为对应约束未完成。

| # | 约束 | 改动点（文件:符号） | 覆盖测试 | 测量命令 | 原始输出 |
|---|------|--------------------|----------|----------|----------|
| 1 | 现象消失且结果与参照逐项一致（五类语料 × 三种喂入粒度，逐位一致） | core/core.py:`measure`（块边界仅由全局采样序号决定，三种粒度同一路径） | check.py 第一节切分矩阵 + /tmp/loudgate_extra_check.py 第 1 组（whole/one/random×20 种子逐位相等断言） | `cd q25_loudgate && python3 check.py` | `OK loudgate`（5 次连跑全过）；补充测试 `RESULT: ALL PASS` |
| 2 | 病态输入下误差不超过 1e-12（大直流、次正规平方、跨量级） | core/core.py:`measure` 内 Kahan 补偿求和 + 首采样平移均值 | check.py 第二节精度矩阵（Decimal 60 位参照）；补充测试 Decimal 80 位参照、1e-14 阈值 | `python3 check.py`；`python3 -I /tmp/loudgate_extra_check.py` | `OK loudgate`；`RESULT: ALL PASS`（含 dc/sub 语料 3 个种子） |
| 3 | 单次调用峰值内存不超过 4 KB（4 MB 输入） | core/core.py:`_workspace`（每线程固定 ≤256×8=2048 字节块缓冲，不随输入增长） | check.py 第四节 4096B…4MiB 五档 `tracemalloc` 峰值断言 `pk <= 4096` | `python3 check.py` | 4 MiB 档实测 `4MB: peak=56 bytes alloc=0`（tracemalloc 增量；工作缓冲预热后复用） |
| 4 | 工作缓冲跨调用复用（不再分配） | core/core.py:`_workspace`（`threading.local` 持有，仅容量不足才扩容） | check.py 第四节 `st["alloc"] == 0` 复算断言；补充测试第 6 组新线程扩容画像 | `python3 check.py`；`python3 -I /tmp/loudgate_extra_check.py` | bench 行 `alloc=0 peak=0`（预热线程）；新线程画像 `alloc 1→2→2, peak 128→1024→1024` |
| 5 | 规模放大 10 倍后吞吐下降不超过 10%（每采样耗时比 ≤1.10） | 流式两遍扫描，O(n) 且无逐块容器，每采样固定工作量 | check.py `scale_best` 三档交替计时断言 `r_scale <= 1.10` | `python3 check.py` | 独立复测 `scale ratio: 0.9873`（每采样 226.9 ns → 227.4 ns，零涨幅量级） |
| 6 | 每类畸形输入的错误编号精确（40001–40006）+ TypeError 契约 | core/core.py:`measure` 参数校验、`_check_sample`（NaN 用 x!=x、Inf 双符号） | check.py 第三节全部错误构造；补充测试第 2 组 NaN/±Inf 在 6 个位置 × 两种粒度共 36 组 | `python3 check.py`；`python3 -I /tmp/loudgate_extra_check.py` | `OK loudgate`；`RESULT: ALL PASS`（40001 非正块长、40002 >256、40003 NaN、40004 ±Inf、40005 空/全静音、40006 不足一块） |
| 7 | 多线程结果与单线程一致（8 线程） | core/core.py:`_LOCAL = threading.local()` 每线程独立工作区，无共享可变状态 | check.py 第五节 Barrier 8 线程并发 + 并发后复算；补充测试第 7 组不同块长强制各线程独立扩容 | `python3 check.py`；`python3 -I /tmp/loudgate_extra_check.py` | `OK loudgate`；`RESULT: ALL PASS` |

补充实测（同机 Python 3.14.4，WSL2，12 核）：

- 吞吐：262144 采样档 **438–448 万采样/秒**，4 MiB 档 **441 万采样/秒**（参考实现约 200 万，约 2.2 倍）。
- 覆盖语料：speech（语音起伏）、dc（大直流偏置）、sub（次正规平方）、mixed（跨量级混排）、silence（近静音，触发 40005）。
- 块长 1–256 全形状冒烟通过；`block=1` 粗糙度恒为 0 符合定义。
- 设计说明：相对门限的下限依赖"全部通过块的能量均值"，数学上必须先见完全部块，故采用两遍流式扫描；两遍均为 O(1) 工作内存，chunks 仅要求可重复遍历（契约原文）。
