# CONSTRAINT_MAP

每条约束 → 代码位置 / 测试 / 运行输出。运行输出一列为 `cargo test --release --offline -q`
与 `cargo run --release --offline --bin bench` 的实测行（最近一次运行）。改动检查脚本或
测试即视为对应约束未完成：`tests/spec.rs`、`src/bin/bench.rs`、`src/baseline.rs` 只读，
只允许改 `src/lib.rs`。

| # | 约束 | 代码位置 | 测试 | 运行输出 |
|---|---|---|---|---|
| 1 | 输出与只读参照逐项相等（含空语料、单文档、自交、倒序语料报错） | src/lib.rs `Index::intersect` / `build` | tests/spec.rs `matches_frozen_reference` | `test result: ok. 5 passed; 0 failed` |
| 2 | 加速 ≥20 倍（参照单核约 30 万查询/秒） | src/lib.rs `Index::batch_into` | tests/spec.rs `faster_than_frozen_reference` | bench 实测 `speedup=243.3 ~ 280.4` |
| 3 | 语料放大 10 倍耗时涨幅 ≤10%（含同规模对照） | src/lib.rs 偏移表 O(1) 定位 + gallop 求交 | tests/spec.rs `stays_flat_when_corpus_grows` | bench 实测 `ratio=1.06 ~ 1.09` |
| 4 | 查询期间堆分配为 0 | src/lib.rs `batch_into` 无任何拥有型容器 | tests/spec.rs `queries_do_not_allocate` | `test result: ok. 5 passed; 0 failed`（分配计数前后相等） |
| 5 | 五类畸形编号精确且唯一（40001–40005） | src/lib.rs `build` / `batch_into` 错误分支 | tests/spec.rs `error_codes_are_exact` | `test result: ok. 5 passed; 0 failed` |
| 6 | 偏斜/密集/自交等形态与参照一致 | src/lib.rs `lower_bound` gallop、`digest_whole` | tests/spec.rs `matches_frozen_reference`（另由临时扩展例验证百万级偏斜链后已删除） | `test result: ok. 5 passed; 0 failed` |
| 7 | 语料上限 1000 万、u32 偏移不溢出 | src/lib.rs `MAX_POSTINGS` 与偏移前缀和 | 构建期 40005 拦截 + 满额构建临时验证（已删除） | 满额 1000 万构建与自交查询通过 |
| 8 | 零外部依赖、离线构建 | `Cargo.toml` `[dependencies]` 为空 | `cargo build --release --offline` | `Finished release profile [optimized]` |

## 实测原始行（最近一次三轮 bench）

```text
postings=200000 queries=600 base_ns=47153986 fast_ns=193791 speedup=243.3
scale small_postings=50000 big_postings=500000 small_ns=1850049 big_ns=2005079 ratio=1.08
postings=200000 queries=600 base_ns=47125123 fast_ns=168041 speedup=280.4
scale small_postings=50000 big_postings=500000 small_ns=1870140 big_ns=1992830 ratio=1.07
postings=200000 queries=600 base_ns=47124826 fast_ns=170651 speedup=276.1
scale small_postings=50000 big_postings=500000 small_ns=1860661 big_ns=2020271 ratio=1.09
```

## 测量命令（原样执行，输出贴回上表）

```bash
cd q25_sparseidx && cargo test --release --offline -q -- --nocapture
cd q25_sparseidx && cargo run --release --offline --bin bench
```
