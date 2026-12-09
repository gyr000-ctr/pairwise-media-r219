//! 只读参照实现：每条查询都从摊平的语料重新扫一遍，正确但极慢。
//! 不要改动本文件；改动它等于放弃“加速倍数”这条约束。

use crate::{Digest, Query};

fn collect(postings: &[(u32, u64)], term: u32) -> Vec<u64> {
    let mut v: Vec<u64> = Vec::new();
    let mut i = 0usize;
    while i < postings.len() {
        let (t, d) = postings[i];
        if t == term {
            v.push(d);
        }
        i += 1;
    }
    v
}

fn merge(a: &[u64], b: &[u64]) -> Digest {
    let mut i = 0usize;
    let mut j = 0usize;
    let mut out = Digest {
        count: 0,
        sum: 0,
        xor: 0,
        first: u64::MAX,
    };
    while i < a.len() && j < b.len() {
        let x = a[i];
        let y = b[j];
        if x < y {
            i += 1;
        } else if y < x {
            j += 1;
        } else {
            if out.count == 0 {
                out.first = x;
            }
            out.count += 1;
            out.sum = out.sum.wrapping_add(x);
            out.xor ^= x;
            i += 1;
            j += 1;
        }
    }
    out
}

pub fn digest_of(postings: &[(u32, u64)], q: Query) -> Digest {
    let a = collect(postings, q.a);
    let b = collect(postings, q.b);
    merge(&a, &b)
}

pub fn batch(postings: &[(u32, u64)], queries: &[Query]) -> Vec<Digest> {
    let mut out = Vec::with_capacity(queries.len());
    for q in queries {
        out.push(digest_of(postings, *q));
    }
    out
}
