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

pub mod baseline;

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

pub struct Index;

impl Index {
    pub fn build(_postings: &[(u32, u64)], _terms: u32) -> Result<Index, u32> {
        todo!()
    }

    pub fn batch_into(&self, _queries: &[Query], _out: &mut [Digest]) -> Result<usize, u32> {
        todo!()
    }
}
