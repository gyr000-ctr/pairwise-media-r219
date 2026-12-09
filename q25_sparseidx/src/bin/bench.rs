use std::time::Instant;

use q25_sparseidx::{baseline, Digest, Index, Query};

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

fn main() {
    let postings = corpus(42, 4_000, 4096, 50);
    let qs = queries(7, 600, 4096);
    let idx = Index::build(&postings, 4096).expect("build failed");

    let mut out = vec![Digest::default(); qs.len()];
    idx.batch_into(&qs, &mut out).expect("batch failed");
    let fast_checksum: u64 = out.iter().map(|d| d.count ^ d.first).fold(0, |a, b| a ^ b);

    let mut base_best = f64::MAX;
    for _ in 0..3 {
        let t0 = Instant::now();
        let slow = baseline::batch(&postings, &qs);
        let dt = t0.elapsed().as_secs_f64();
        if dt < base_best {
            base_best = dt;
        }
        let slow_checksum: u64 = slow.iter().map(|d| d.count ^ d.first).fold(0, |a, b| a ^ b);
        assert_eq!(slow_checksum, fast_checksum);
    }
    let mut fast_best = f64::MAX;
    for _ in 0..5 {
        let t0 = Instant::now();
        idx.batch_into(&qs, &mut out).expect("batch failed");
        let dt = t0.elapsed().as_secs_f64();
        if dt < fast_best {
            fast_best = dt;
        }
    }
    let base_ns = (base_best * 1e9) as u64;
    let fast_ns = ((fast_best * 1e9) as u64).max(1);
    println!("postings={} queries={} base_ns={} fast_ns={} speedup={:.1}",
             postings.len(), qs.len(), base_ns, fast_ns,
             base_ns as f64 / fast_ns as f64);

    let small = corpus(51, 1_000, 128, 50);
    let big = corpus(51, 10_000, 1280, 50);
    let qs2 = queries(11, 800, 128);
    let mut out2 = vec![Digest::default(); qs2.len()];
    let si = Index::build(&small, 128).expect("build failed");
    let bi = Index::build(&big, 1280).expect("build failed");
    si.batch_into(&qs2, &mut out2).expect("batch failed");
    bi.batch_into(&qs2, &mut out2).expect("batch failed");
    let mut t_small = f64::MAX;
    let mut t_big = f64::MAX;
    for _ in 0..7 {
        let t0 = Instant::now();
        si.batch_into(&qs2, &mut out2).expect("batch failed");
        let dt = t0.elapsed().as_secs_f64();
        if dt < t_small {
            t_small = dt;
        }
        let t0 = Instant::now();
        bi.batch_into(&qs2, &mut out2).expect("batch failed");
        let dt = t0.elapsed().as_secs_f64();
        if dt < t_big {
            t_big = dt;
        }
    }
    println!("scale small_postings={} big_postings={} small_ns={} big_ns={} ratio={:.2}",
             small.len(), big.len(), (t_small * 1e9) as u64, (t_big * 1e9) as u64,
             t_big / t_small);
    println!("done");
}
