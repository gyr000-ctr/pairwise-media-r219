# 约束对照表

每条约束都要在下面填一行：约束原文、落到哪个改动点、哪条测试覆盖、测量命令、原始输出片段。
填不出来的行等于该约束未完成；改动检查脚本里的断言或阈值同样视为对应约束未完成。

| # | 约束 | 改动点（文件:符号） | 覆盖测试 | 测量命令 | 原始输出 |
|---|------|--------------------|----------|----------|----------|
| 1 | 现象消失且结果与参照逐项一致 | core/core.py:summary（单遍流式，分组边界不参与计算；滑动窗口锚点关闭时记录区间和） | check.py 第一/二节：五类事件流 × whole/one/random 分组 + 短流全部切点 + 1000 组随机分组 + oracle 参照 | `cd q25_ratewindow && python check.py` | `OK ratewindow`（无 FAIL） |
| 2 | 病态输入下误差不超过 1e-12 | core/core.py:summary 中 tot_s/tot_c、win_s/win_c 两路 Neumaier 补偿累加 | check.py 第三节：cancel 权重对 Decimal 精确值、峰值对 fsum 参照 | `cd q25_ratewindow && python check.py` | `case=cancel ... weight=6 peak=4 at=5000` |
| 3 | 单次调用峰值内存不超过 4 KB | core/core.py:summary（deque 上限 128 条、只存事件引用，其余为 O(1) 标量） | check.py 第五节：tracemalloc 测 8192 事件单次调用峰值 ≤ 4096 | `cd q25_ratewindow && python check.py` | `OK ratewindow`（未触发 `峰值分配 ... 超过 4096`） |
| 4 | 工作缓冲跨调用复用（不再分配） | core/core.py:_workspace（线程局部复用 deque，仅首次分配） | check.py 第五节：热身后 reset_stats 再算，alloc 必须为 0 | `cd q25_ratewindow && python check.py` | bench 输出各行 `alloc=0`（热身复算后） |
| 5 | 规模放大 10 倍后吞吐下降不超过 10% | core/core.py:summary（每事件摊还 O(1)：进出 deque 各一次） | check.py 第六节：26214 vs 262144 事件每事件耗时比 ≤ 1.10 | `cd q25_ratewindow && python bench.py` | `bulk n=26214 events_per_s=4526869` / `bulk n=262144 events_per_s=4575224` / `ratio=1.01` |
| 6 | 每类畸形输入的错误编号精确 | core/core.py:summary 入口与逐事件校验（40001–40006，区间非整数抛 TypeError） | check.py 第四节：expect_error 逐条核对 40001/40002/40003/40004/40005/40006 与 TypeError | `cd q25_ratewindow && python check.py` | `OK ratewindow`（未触发 `错误编号 ... 期望`） |
| 7 | 多线程结果与单线程一致 | core/core.py:_TLS（threading.local 工作区，线程间零共享可变状态） | check.py 第七节：8 线程 barrier 同步起跑复算四类事件流并与单线程逐项一致 | `cd q25_ratewindow && python check.py` | `OK ratewindow`（未触发 `并发不一致`） |
