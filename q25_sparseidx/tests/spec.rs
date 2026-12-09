//! 验收侧性质测试：与只读参照逐项相等、错误编号、查询期零分配、加速倍数、规模平坦。
use std::alloc::{GlobalAlloc, Layout, System};
use std::cell::Cell;
use std::time::Instant;

use q25_sparseidx::{baseline, Digest, Index, Query};

thread_local! {
    static LOCAL_ALLOCS: Cell<usize> = const { Cell::new(0) };
}

struct Counting;

unsafe impl GlobalAlloc for Counting {
    unsafe fn alloc(&self, layout: Layout) -> *mut u8 {
        LOCAL_ALLOCS.with(|c| c.set(c.get() + 1));
        System.alloc(layout)
    }
    unsafe fn dealloc(&self, ptr: *mut u8, layout: Layout) {
        System.dealloc(ptr, layout)
    }
    unsafe fn realloc(&self, ptr: *mut u8, layout: Layout, new_size: usize) -> *mut u8 {
        LOCAL_ALLOCS.with(|c| c.set(c.get() + 1));
        System.realloc(ptr, layout, new_size)
    }
    unsafe fn alloc_zeroed(&self, layout: Layout) -> *mut u8 {
        LOCAL_ALLOCS.with(|c| c.set(c.get() + 1));
        System.alloc_zeroed(layout)
    }
}

#[global_allocator]
static ALLOC: Counting = Counting;

fn corpus(seed: u64, docs: u64, terms: u32, per_doc: usize) -> Vec<(u32, u64)> {
    let mut v: Vec<(u32, u64)> = Vec::new();
    let mut x = seed | 1;
    for d in 0..docs {
        let mut chosen: Vec<u32> = Vec::with_capacity(per_doc);
        let mut guard = 0usize;
        while chosen.len() < per_doc {
            x = x
                .wrapping_mul(6364136223846793005)
                .wrapping_add(1442695040888963407);
            guard += 1;
            if guard > per_doc * 64 {
                break;
            }
            let t = ((x >> 33) as u32) % terms;
            if !chosen.contains(&t) {
                chosen.push(t);
            }
        }
        for t in chosen {
            v.push((t, d));
        }
    }
    v.sort_unstable();
    v
}

fn queries(seed: u64, n: usize, terms: u32) -> Vec<Query> {
    let mut out = Vec::with_capacity(n);
    let mut x = seed | 1;
    for _ in 0..n {
        x = x
            .wrapping_mul(2862933555777941757)
            .wrapping_add(3037000493);
        let a = ((x >> 33) as u32) % terms;
        x = x
            .wrapping_mul(2862933555777941757)
            .wrapping_add(3037000493);
        let b = ((x >> 33) as u32) % terms;
        out.push(Query { a, b });
    }
    out
}

fn same(got: &Digest, exp: &Digest) -> bool {
    got.count == exp.count
        && got.sum == exp.sum
        && got.xor == exp.xor
        && got.first == exp.first
}

fn check_case(postings: &[(u32, u64)], terms: u32, qs: &[Query]) {
    let idx = Index::build(postings, terms).expect("建索引失败");
    let mut out = vec![Digest::default(); qs.len()];
    let n = idx.batch_into(qs, &mut out).expect("批量查询失败");
    assert_eq!(n, qs.len(), "写入条数不对");
    let slow = baseline::batch(postings, qs);
    for k in 0..qs.len() {
        assert!(
            same(&out[k], &slow[k]),
            "第 {} 条查询 ({} , {}) 摘要不一致：{:?} vs {:?}",
            k,
            qs[k].a,
            qs[k].b,
            out[k],
            slow[k]
        );
    }
}

#[test]
fn matches_frozen_reference() {
    for (docs, terms, per_doc, nq) in [(200u64, 16u32, 6usize, 40usize), (2_000, 64, 20, 120)] {
        let p = corpus(3, docs, terms, per_doc);
        let qs = queries(5, nq, terms);
        check_case(&p, terms, &qs);
    }
    // 空语料、单文档、以及两个术语相同时的交集
    let empty: Vec<(u32, u64)> = Vec::new();
    let idx = Index::build(&empty, 4).expect("空语料建索引失败");
    let mut out = vec![Digest::default(); 3];
    let qs = [Query { a: 0, b: 1 }, Query { a: 2, b: 2 }, Query { a: 3, b: 0 }];
    assert_eq!(idx.batch_into(&qs, &mut out).expect("空语料查询失败"), 3);
    for d in out.iter() {
        assert_eq!(d.count, 0, "空语料交集计数应为 0");
        assert_eq!(d.first, u64::MAX, "空语料最小文档编号应为 u64::MAX");
        assert_eq!(d.sum, 0);
        assert_eq!(d.xor, 0);
    }
    let one = [(7u32, 42u64)];
    check_case(&one, 8, &[Query { a: 7, b: 7 }, Query { a: 0, b: 7 }]);
    // 语料按术语倒序给出时必须报错
    let sorted = corpus(9, 64, 8, 4);
    let mut term_desc = sorted.clone();
    term_desc.sort_unstable_by_key(|&(t, d)| (std::cmp::Reverse(t), d));
    assert_ne!(term_desc, sorted, "构造的倒序语料与原语料相同");
    assert_eq!(Index::build(&term_desc, 8).err(), Some(40003));
}

#[test]
fn error_codes_are_exact() {
    let good = corpus(13, 128, 16, 5);
    assert_eq!(Index::build(&good, 16).err(), None);
    assert_eq!(
        Index::build(&good, 4).err(),
        Some(40001),
        "术语越界应报 40001"
    );
    let mut dup = good.clone();
    dup.push(dup[0]);
    dup.sort_unstable_by_key(|&(t, d)| (t, d));
    assert_eq!(Index::build(&dup, 16).err(), Some(40004), "重复文档应报 40004");
    let mut back = good.clone();
    back.sort_unstable_by_key(|&(t, d)| (t, std::cmp::Reverse(d)));
    back.sort_unstable_by_key(|&(t, _d)| t);
    if back != good {
        assert_eq!(Index::build(&back, 16).err(), Some(40004), "文档回退应报 40004");
    }
    let mut unterm = good.clone();
    let n = unterm.len();
    unterm.swap(0, n - 1);
    assert_eq!(Index::build(&unterm, 16).err(), Some(40003), "术语回退应报 40003");
    let idx = Index::build(&good, 16).expect("建索引失败");
    let mut out = vec![Digest::default(); 2];
    assert_eq!(
        idx.batch_into(&[Query { a: 0, b: 1 }, Query { a: 0, b: 2 }], &mut out[..1]).err(),
        Some(40002),
        "输出切片过短应报 40002"
    );
    assert_eq!(
        idx.batch_into(&[Query { a: 0, b: 16 }], &mut out).err(),
        Some(40001),
        "查询术语越界应报 40001"
    );
    assert_eq!(idx.batch_into(&[Query { a: 16, b: 0 }], &mut out).err(), Some(40001));
}

#[test]
fn queries_do_not_allocate() {
    let p = corpus(23, 1_000, 64, 20);
    let qs = queries(29, 400, 64);
    let idx = Index::build(&p, 64).expect("建索引失败");
    let mut out = vec![Digest::default(); qs.len()];
    idx.batch_into(&qs, &mut out).expect("热身失败");
    let before = LOCAL_ALLOCS.with(|c| c.get());
    let n = idx.batch_into(&qs, &mut out).expect("批量查询失败");
    let after = LOCAL_ALLOCS.with(|c| c.get());
    assert_eq!(n, qs.len());
    assert_eq!(
        after, before,
        "查询期间发生了 {} 次堆分配，要求 0 次",
        after - before
    );
}

#[test]
fn faster_than_frozen_reference() {
    let p = corpus(42, 4_000, 4_096, 50);
    let qs = queries(7, 600, 4_096);
    let idx = Index::build(&p, 4_096).expect("建索引失败");
    let mut out = vec![Digest::default(); qs.len()];
    let mut base_ns: u128 = u128::MAX;
    for _ in 0..3 {
        let t0 = Instant::now();
        let slow = baseline::batch(&p, &qs);
        let dt = t0.elapsed().as_nanos();
        assert_eq!(slow.len(), qs.len());
        if dt < base_ns {
            base_ns = dt;
        }
    }
    let mut fast_ns: u128 = u128::MAX;
    for _ in 0..7 {
        let t0 = Instant::now();
        idx.batch_into(&qs, &mut out).expect("批量查询失败");
        let dt = t0.elapsed().as_nanos();
        if dt < fast_ns {
            fast_ns = dt;
        }
    }
    let fast_ns = fast_ns.max(1);
    assert!(
        base_ns >= 20 * fast_ns,
        "加速倍数不足 20 倍：参照 {} ns，本实现 {} ns",
        base_ns,
        fast_ns
    );
}

#[test]
fn stays_flat_when_corpus_grows() {
    let small = corpus(51, 1_000, 128, 50);
    let big = corpus(51, 10_000, 1_280, 50);
    let ctrl = corpus(52, 1_000, 128, 50);
    let qs = queries(11, 1_200, 128);
    let si = Index::build(&small, 128).expect("建索引失败");
    let bi = Index::build(&big, 1_280).expect("建索引失败");
    let ci = Index::build(&ctrl, 128).expect("建索引失败");
    let mut out = vec![Digest::default(); qs.len()];
    si.batch_into(&qs, &mut out).expect("批量查询失败");
    bi.batch_into(&qs, &mut out).expect("批量查询失败");
    ci.batch_into(&qs, &mut out).expect("批量查询失败");
    let mut t_small: u128 = u128::MAX;
    let mut t_big: u128 = u128::MAX;
    let mut t_ctrl: u128 = u128::MAX;
    for _ in 0..11 {
        let t0 = Instant::now();
        si.batch_into(&qs, &mut out).expect("批量查询失败");
        let dt = t0.elapsed().as_nanos();
        if dt < t_small {
            t_small = dt;
        }
        let t0 = Instant::now();
        bi.batch_into(&qs, &mut out).expect("批量查询失败");
        let dt = t0.elapsed().as_nanos();
        if dt < t_big {
            t_big = dt;
        }
        let t0 = Instant::now();
        ci.batch_into(&qs, &mut out).expect("批量查询失败");
        let dt = t0.elapsed().as_nanos();
        if dt < t_ctrl {
            t_ctrl = dt;
        }
    }
    let r_scale = t_big as f64 / t_small as f64;
    let r_ctrl = t_ctrl as f64 / t_small as f64;
    assert!(
        r_scale <= 1.10 * if r_ctrl > 1.0 { r_ctrl } else { 1.0 },
        "语料放大 10 倍后耗时比为 {:.2}，同规模对照比为 {:.2}",
        r_scale,
        r_ctrl
    );
}
