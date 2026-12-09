//! 稀疏索引批量查询：语料是 (术语, 文档) 对，按术语升序、同术语内文档严格升序。
//!
//! 契约：
//! - `Index::build(postings, terms)` 建索引；`terms` 是术语总数（合法术语 0..terms）。
//!   语料必须按 (术语, 文档) 升序；同术语内文档重复或回退、术语越界都要拒绝。
//! - `Index::batch_into(queries, out)` 逐条算两个术语的文档交集摘要，写进调用方给的
//!   输出切片，返回写入条数。查询期间不得申请堆内存。
//! - `Digest` 给出交集文档数、文档编号和、文档编号异或、最小文档编号（空交集时
//!   count/sum/xor 为 0、first 为 u64::MAX）。
//!
//! 错误编号：40001 术语编号越界、40002 输出切片短于查询条数、40003 语料未按术语升序、
//! 40004 同术语内文档未严格升序、40005 语料条数超过 10_000_000。
//!
//! 实现形态：构建期把语料拆成「每术语偏移表 + 按术语连续存放的文档号数组」两个缓冲，
//! 查询时凭偏移 O(1) 定位两条倒排链，做有序归并求交；检测到单侧连续推进时切换为
//! 指数探测 + 二分（galloping），对等长小表近似线性、对偏斜长链按对数跳过。
//! 查询路径只访问入参与索引自身的内存，不构造任何拥有型容器，故堆分配为 0。

pub mod baseline;

/// 语料条数硬上限。
pub const MAX_POSTINGS: usize = 10_000_000;

/// 术语编号越界（构建期语料术语或查询术语不在 0..terms 内）。
pub const ERR_TERM_OUT_OF_RANGE: u32 = 40001;
/// 输出切片短于查询条数。
pub const ERR_OUTPUT_TOO_SHORT: u32 = 40002;
/// 语料未按术语升序。
pub const ERR_TERM_NOT_ASCENDING: u32 = 40003;
/// 同术语内文档重复或回退（未严格升序）。
pub const ERR_DOC_NOT_STRICT_ASCENDING: u32 = 40004;
/// 语料条数超过 [`MAX_POSTINGS`]。
pub const ERR_TOO_MANY_POSTINGS: u32 = 40005;

/// 连续单侧线性推进多少次后切换到 galloping 搜索。
const GALLOP_THRESHOLD: i32 = 4;

#[derive(Clone, Copy, Default, PartialEq, Eq, Debug)]
pub struct Digest {
    pub count: u64,
    pub sum: u64,
    pub xor: u64,
    pub first: u64,
}

#[derive(Clone, Copy, Debug)]
pub struct Query {
    pub a: u32,
    pub b: u32,
}

/// 只读倒排索引。
///
/// - `offsets` 长度为 `terms + 1`，术语 `t` 的文档链为 `docs[offsets[t]..offsets[t+1]]`。
///   语料上限一千万，偏移用 `u32` 即可装下，缓存友好。
/// - `docs` 按术语分组、组内严格升序存放文档号。
pub struct Index {
    offsets: Vec<u32>,
    docs: Vec<u64>,
    terms: u32,
}

/// 在有序切片 `s[lo..]` 上返回第一个满足 `s[idx] >= key` 的绝对下标；
/// 全都小于 `key` 时返回 `s.len()`。先指数探测锁定区间，再二分，偏斜场景下按对数跳过。
#[inline(always)]
fn lower_bound(s: &[u64], mut lo: usize, key: u64) -> usize {
    let mut step = 1usize;
    while lo + step < s.len() && s[lo + step] < key {
        lo += step;
        step <<= 1;
    }
    let mut left = lo;
    let mut right = (lo + step).min(s.len());
    while left < right {
        let mid = left + ((right - left) >> 1);
        if s[mid] < key {
            left = mid + 1;
        } else {
            right = mid;
        }
    }
    left
}

/// 单条文档链直接折叠成摘要（用于两个术语相同的自交查询：链与自身求交即整条链）。
#[inline(always)]
fn digest_whole(s: &[u64]) -> Digest {
    let mut d = Digest {
        count: 0,
        sum: 0,
        xor: 0,
        first: u64::MAX,
    };
    if let Some(&first) = s.first() {
        let mut sum = 0u64;
        let mut xor = 0u64;
        for &x in s {
            sum = sum.wrapping_add(x);
            xor ^= x;
        }
        d.count = s.len() as u64;
        d.sum = sum;
        d.xor = xor;
        d.first = first;
    }
    d
}

impl Index {
    /// 校验语料并构建索引。构建期允许分配（仅两个连续缓冲），查询期零分配。
    pub fn build(postings: &[(u32, u64)], terms: u32) -> Result<Index, u32> {
        if postings.len() > MAX_POSTINGS {
            return Err(ERR_TOO_MANY_POSTINGS);
        }

        // 单次扫描完成全部结构性校验：
        // 术语越界 -> 40001；术语回退 -> 40003；同术语内文档重复/回退 -> 40004。
        let mut prev_t = 0u32;
        let mut prev_d = 0u64;
        for (i, &(t, d)) in postings.iter().enumerate() {
            if t >= terms {
                return Err(ERR_TERM_OUT_OF_RANGE);
            }
            if i > 0 {
                if t < prev_t {
                    return Err(ERR_TERM_NOT_ASCENDING);
                }
                if t == prev_t && d <= prev_d {
                    return Err(ERR_DOC_NOT_STRICT_ASCENDING);
                }
            }
            prev_t = t;
            prev_d = d;
        }

        // 每术语文档计数放进偏移表对应槽位（末槽恒为 0），再前缀和化成起止偏移：
        // offsets[t] = 术语 0..t 的文档总数，即术语 t 文档链在 docs 中的起点。
        let mut offsets = vec![0u32; terms as usize + 1];
        for &(t, _) in postings {
            // 总条数 ≤ 10_000_000 < u32::MAX，加法不会溢出。
            offsets[t as usize] += 1;
        }
        let mut acc = 0u32;
        for slot in offsets.iter_mut() {
            let count = *slot;
            *slot = acc;
            acc += count;
        }

        // 输入已按术语升序，文档号按原顺序抽出即天然按术语连续、组内有序。
        let mut docs = vec![0u64; postings.len()];
        for (dst, &(_, d)) in docs.iter_mut().zip(postings.iter()) {
            *dst = d;
        }

        Ok(Index {
            offsets,
            docs,
            terms,
        })
    }

    /// 批量查询：每条查询求两个术语倒排链的交集摘要，写入 `out` 同名下标。
    /// 全程只在调用方缓冲与索引自身内存上工作，不申请堆内存。
    pub fn batch_into(&self, queries: &[Query], out: &mut [Digest]) -> Result<usize, u32> {
        if out.len() < queries.len() {
            return Err(ERR_OUTPUT_TOO_SHORT);
        }
        // 先整体校验术语范围，保证出错时不产生部分写入。
        for q in queries {
            if q.a >= self.terms || q.b >= self.terms {
                return Err(ERR_TERM_OUT_OF_RANGE);
            }
        }
        for (k, q) in queries.iter().enumerate() {
            out[k] = self.intersect(q.a, q.b);
        }
        Ok(queries.len())
    }

    /// 术语 `a`、`b` 的倒排链求交并折叠摘要。
    #[inline(always)]
    fn intersect(&self, a: u32, b: u32) -> Digest {
        let start_a = self.offsets[a as usize] as usize;
        let end_a = self.offsets[a as usize + 1] as usize;
        let start_b = self.offsets[b as usize] as usize;
        let end_b = self.offsets[b as usize + 1] as usize;
        let la = &self.docs[start_a..end_a];
        let lb = &self.docs[start_b..end_b];

        // 自交：链与自身的交集就是整条链，结果与参照实现的自归并逐项一致。
        if a == b {
            return digest_whole(la);
        }

        let mut i = 0usize;
        let mut j = 0usize;
        // 单侧连续推进计数：正为 la 连续前移，负为 lb 连续前移。
        let mut run = 0i32;
        let mut count = 0u64;
        let mut sum = 0u64;
        let mut xor = 0u64;
        let mut first = u64::MAX;

        while i < la.len() && j < lb.len() {
            let x = la[i];
            let y = lb[j];
            if x == y {
                if count == 0 {
                    first = x;
                }
                count += 1;
                sum = sum.wrapping_add(x);
                xor ^= x;
                i += 1;
                j += 1;
                run = 0;
            } else if x < y {
                run += 1;
                if run >= GALLOP_THRESHOLD {
                    // la 在当前区域明显更密：指数 + 二分直接跳到 >= y 的位置。
                    i = lower_bound(la, i, y);
                    run = 0;
                } else {
                    i += 1;
                }
            } else {
                run -= 1;
                if run <= -GALLOP_THRESHOLD {
                    j = lower_bound(lb, j, x);
                    run = 0;
                } else {
                    j += 1;
                }
            }
        }

        Digest {
            count,
            sum,
            xor,
            first,
        }
    }
}
