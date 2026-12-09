# 约束对照表（q25_streamcsv 实填）

每条约束对应到实现改动点、覆盖测试、测量命令与本轮真实输出片段。
官方验收命令为 `cd q25_streamcsv && python check.py`（退出码 0 并打印 `OK streamcsv`）；
下表“原始输出”均取自本机 Python 3.14.4（`/home/gyr/.local/bin/python` 与
`/usr/bin/python3` 均为 3.14.4）的实际运行。未改动 `check.py`、`cases.py`、`bench.py`
中的任何断言或阈值；唯一代码改动是 `core/core.py`（由 `raise NotImplementedError`
实现为完整流式状态机），并补填本对照表。

| # | 约束原文（摘） | 改动点（文件:符号） | 覆盖测试 | 测量命令 | 原始输出片段 |
|---|----------------|--------------------|----------|----------|--------------|
| 1 | 功能矩阵覆盖纯字段、引用字段、混合、宽行、连续空行、空输入六类，少一类即不合格；记录条数/字段值与仓库只读参照逐项一致 | `core/core.py:parse` 六态状态机（`_EMPTY/_PLAIN/_QUOTED/_QESC/_CLOSED`）+ 收尾规则 | `check.py` 第一节遍历 `cases.PUBLIC=("plain","quoted","mixed","wide","blank","empty")`，每类比对 `cases.expected`（标准库 csv）与 `cases.baseline_records` 两条参照；补充套件对 44 个种子×6 类×14 种切分共 8712 项断言 | `python check.py`；`python /tmp/csvwork/extended_check.py` | `OK streamcsv`（exit=0）；补充套件 `[1] ... checks so far: 8712 fails: 0`。bench 语料行数：`case=plain rows=40 fields=240`、`quoted rows=30 fields=150`、`mixed rows=40 fields=280`、`wide rows=12 fields=288` |
| 2 | 任意切分（逐字节、对半、随机千组、任意两个切点与字段边界）下记录条数、字段值、字节数与参照逐项一致 | 解析状态（mode/idx/rec/引号转义待判 `_QESC`）全部为 `parse` 调用内局部变量，跨 chunk 无损续接；`consumed += len(chunk)` 统计消费字节 | `check.py` 第一节 whole/one + seed 1/2/5/41 随机切；第二节 blank 文本全部 `(i,j)` 两切点 81 组合 + mixed[:120] 1000 组随机；补充套件另做 16 个边界文本的全部两切点/四切点枚举（累计 10797 项）与 5004 组随机切点（24141 项），并对每个 parse 校验 `info["bytes"]==len(data)` | `python check.py`；`python /tmp/csvwork/extended_check.py` | check 第二节无 `FAIL 切点`/`FAIL 随机切分` 即通过；补充套件 `[2] ... 10797 fails: 0`、`[3] ... 24141 fails: 0`、末行 `TOTAL CHECKS=24377 FAILS=0` / `EXTENDED ALL PASS` |
| 3 | 结尾引号未闭合、引号内连续两个双引号之后仍未闭合 → 固定 40001 | `core/core.py:parse` 流末 `if mode == _QUOTED: raise ValueError(E_UNTERMINATED)`；`_QESC` 在 EOF 按闭合处理 | `check.py` 第四节 `malformed("unterminated")='a,"bcd\n'→40001`、`malformed("unterminated_escaped")='a,"b""c'→40001`，各跑 whole/one 两模式；补充套件 8 个 40001 变体×3 切分 | `python check.py` | 无 `FAIL 错误编号`；`expect_error` 两模式均通过（check  exit=0） |
| 4 | 未引用字段里出现双引号 → 40002 | `core/core.py` `_PLAIN` 分支 `if b == _QUOTE: raise ValueError(E_MIDQUOTE)`（字段已有内容时引号即非法；字段起点的引号走 `_EMPTY→_QUOTED`） | `check.py` `malformed("midquote")='ab"cd,e\n'→40002` whole/one；补充套件 5 个变体（含 `"ok",ab"cd\n` 等） | `python check.py` | 通过；补充 `[5] malformed variants ... 24256 fails: 0` |
| 5 | 单个字段超过 2048 字节 → 40003；恰为 2048 放行；空/短/近 2048 宽字段同流混排并各自复位 | 线程私有定长 `bytearray(CAP)`，写前 `if idx >= CAP: raise E_TOOLONG`（按输出字节计数，`""` 转义只计一个字面引号）；每字段收尾 `idx=0` 复位 | `check.py` `malformed("toolong")="x,"+"y"*2049+"\n"→40003`；补充套件验证 2048 普通/引用/EOF 四种合法形态、2049 三种形态、转义对折算后的 2048/2049 边界，以及 `空,短,"",W*2048,"",""` 混排流三条记录精确比对 | `python /tmp/csvwork/extended_check.py`（[4] 段）；`python /tmp/csvwork/peak_scn.py big2048` | `[4] 2048 boundary ... 24173 fails: 0`；`scn=big2048 bytes=2071 rows=1 fields=5 self_peak=2048 alloc=0 tracemalloc_peak=2810 GATE=PASS`；`manywide ... self_peak=2040 tracemalloc_peak=3188 GATE=PASS` |
| 6 | 出现 NUL 字节 → 40004 | 内层循环首条 `if b == _NUL: raise ValueError(E_NUL)`，优先级高于任何状态（引号内 NUL 同样命中） | `check.py` `malformed("nul")="a,b\x00c\n"→40004` whole/one；补充套件 5 个位置变体（含 `"\x00"`、`a,"x\x00y"`） | `python check.py`；`python /tmp/csvwork/extended_check.py` | 全部通过，无 `FAIL ... 40004` |
| 7 | 闭合引号之后既非逗号也非行尾 → 40005 | 新增 `_CLOSED`/`_QESC` 闭合后首字节判定：仅 `,` 与 `\n`（及流结束）合法，其余字节（字母、空格、制表、`\r`、另一个引号）抛 `E_AFTER_QUOTE` | `check.py` `malformed("afterquote")='"ab"cd,e\n'→40005` whole/one，并与好文本拼接在 whole 模式复跑；补充套件 7 个变体 | `python check.py` | 通过；check 第四节拼接用例（`[good 前半]+坏文本`、`[good, 坏文本]` 两 chunk）均得到 40005 |
| 8 | 报错之后同一入口仍可继续解析下一段 | 所有解析状态为 `parse` 栈局部变量；线程私有缓冲在每次调用以 `idx=0` 重新起写、旧字节按长度覆盖；错误只抛出固定编号，不污染模块/线程状态 | `check.py` 第四节：三种坏文本拼接报错后 `collect(good)` 与参照一致；补充套件 6 类坏文本×3 轮“坏→好”交替 + 50 次随机切分交错恢复 | `python check.py`；`python /tmp/csvwork/smoke.py` | check 打印 `OK streamcsv`；smoke 输出 `recovery OK; stats: {... 'alloc': 1}`（全新进程首次分配一次缓冲，之后复用）、`SMOKE ALL OK` |
| 9 | 接收者非可调用对象抛 TypeError | `parse` 入口 `if not callable(emit): raise TypeError`（先于任何消费） | `check.py` 第四节 `core.parse([b"a,b\n"], None)` 期望 TypeError；补充套件覆盖 `None/123/"x"` | `python check.py` | check 该用例通过（否则 `FAIL 非可调用的接收者`） |
| 10 | 峰值内存不超过 4 KB；字段缓冲跨调用复用；复算零字段缓冲分配 | `_FieldBuffer`（`__slots__=("buf","view")`）每线程一份 `bytearray(2048)`+`memoryview`，存于 `threading.local`；`_STATS["alloc"]` 仅在该线程首次建缓冲时 +1；`stats()["peak_bytes"]` 报本次最大字段长度（≤2048）；字段字符串经 `codecs.ascii_decode(memoryview_slice)` 零中间拷贝解码 | `check.py` 第三节 tier(4096/1MB/4MB)：复算后 `st["alloc"]==0`、`st["peak_bytes"]<=4096`，并对 4096 与 1MB 做 `tracemalloc` 峰值 ≤4096；补充套件逐场景全新进程测峰值 | `python check.py`；`python /tmp/csvwork/repro_peak.py`；`for s in bulk4k bulk1m widecase big600 big2048 manywide; do python /tmp/csvwork/peak_scn.py $s; done` | check 无 `FAIL ... 峰值分配`/`又分配`；`repro_peak.py`：`n=4096 ... tracemalloc pk=842 PASS=True`、`n=1048576 ... tracemalloc pk=964 PASS=True`；`peak_scn`：bulk4k=1122、bulk1m=1244、widecase=2052、big600=1225、big2048=2810、manywide=3188，全部 `GATE=PASS`；`bench.py` 中预热后 `alloc=0 peak=20` |
| 11 | 单核每秒不少于 900 万字节 | 单趟字节状态机 + 常量状态分支 + C 级 ASCII 解码；无随文本增长的容器；每字节 O(1) | `bench.py`（check 末尾自动执行）测 bulk 1MB/4MB；补充套件 best-of-7 覆盖 bulk 两档、种子 21、最密 1 字符字段文本、mixed/wide，并额外用 check 的 digest 接收者测端到端成本 | `python bench.py`；`python /tmp/csvwork/perf_digest.py` | `bulk 1mb ... rate_bps=19107770`、`bulk 4mb ... rate_bps=19273165`（约 19 MB/s，≥9e6 两倍余量）；digest 端到端 best：`bulk1m=17.56 MB/s`、`bulk4m=17.24 MB/s`、最密短字段 `short1char-fields=9.29 MB/s`，全部 `OK>=9` |
| 12 | 规模放大 10 倍每字节成本涨幅不超过 10% | 线性单趟扫描；复用缓冲无扩容；记录/字段对象随记录数线性产生并即时回收 | `check.py` 第三节 `scale_best`：100KB(small,seed41)/1MB(big,seed42)/100KB(ctrl,seed43) 三档交替、关分代回收、`time.process_time`、4 reps×3 rounds，比值 `(b/a)*(su/bu)/max(1,c/a)` 须 ≤ `SCALE_TOL_RATIO=1.10` | `python check.py`（内置断言）；`python /tmp/csvwork/extended_check.py` 第 [10] 段同法复算 | check 通过（`r_scale>1.10` 才 `FAIL 文本放大...`，未见）；补充同法输出 `scale per-byte cost ratio best=0.9905 (limit 1.10)`（另一轮 0.9244）；bench `ratio=1.01`（4MB/1MB 速率比） |
| 13 | 八线程并发结果与单线程一致 | 每线程独立 `threading.local` 字段缓冲与独立调用栈状态；`_STATS` 仅做整数计数（GIL 下赋值原子）；解析不修改入参 chunks | `check.py` 第五节 `Barrier(8)`，8 线程各跑 2 轮、4 个语料、random 切分并与参照比对；补充套件 8 线程×6 轮（含行数）+ 16 线程逐字节切分压力 | `python check.py`；`python /tmp/csvwork/extended_check.py` 第 [11] 段 | check 无 `FAIL 并发不一致`；补充 `[11] ... concurrency wall 0.01s errors=0`、`check(not errors2...)` 通过 |
| 14 | 可被 Python 直接导入调用；逐条回调交付记录；回吐记录数/字段总数/消费字节数 | `core/__init__.py` 已 `from .core import *`；`parse(chunks, emit)` 返回 `{"rows","fields","bytes"}`，每条记录以 `list[str]` 回调一次；另兼容直接传整段 bytes-like | 网关式冒烟：3 字节生成器切块（引号内逗号/换行/转义引号跨块）、裸 `b"a,b\n\nc\n"`、六码、坏后恢复、TypeError | `python /tmp/csvwork/smoke.py`；在 `q25_streamcsv` 目录 `python -c "import core; print(core.parse([b'a,b\n'], lambda r: None))"` | smoke：`info: {'rows': 3, 'fields': 5, 'bytes': 33}`，交付 `[['order','note'],['O-1, x','line2'],['a"b']]`；`SMOKE ALL OK`；check 内 `import core; core.parse(...)` 全程可用 |

## 复现实验命令（均在本机执行，无外部依赖）

```bash
cd /home/gyr/feedback/uid77110/q25_streamcsv
python check.py     # 官方验收：功能 + 切分等价 + 错误编号 + 资源 + 规模 + 并发 + bench，期望末行 OK streamcsv，退出码 0
python bench.py     # 指标速览：六类小语料计数与 bulk 1MB/4MB 吞吐
```

补充独立验证脚本位于 `/tmp/csvwork/`（仓库外，不影响交付树）：
`extended_check.py`（24377 项断言）、`peak_scn.py`（逐场景全新进程 tracemalloc 峰值）、
`perf_digest.py`（含 digest 接收者的吞吐余量）、`smoke.py`（网关式导入冒烟）、
`repro_peak.py`（复刻 check 的 tier 峰值流程）。

## 结论

任务书列出的六类功能文本、六类畸形（对应 40001–40005 五个编号，其中两种未闭合
形态同为 40001）、任意切分逐项一致、4KB 工作缓冲与跨调用复用、≥9 MB/s、
10× 规模成本涨幅 ≤10%、八线程一致性均有自动化测试与实测输出支撑；
官方 `check.py` 退出码 0。
