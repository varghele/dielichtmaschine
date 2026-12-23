//! What Python hands over: one long list of numbers, read in order. Whole
//! numbers up to 2^53 are exact in it, a text is its length and its bytes,
//! a list its length and its entries (utils/artnet/rust_tape.py writes it).

pub struct Tape<'a> {
    data: &'a [f64],
    at: usize,
}

impl<'a> Tape<'a> {
    pub fn new(data: &'a [f64]) -> Self {
        Tape { data, at: 0 }
    }
    pub fn f(&mut self) -> f64 {
        let value = self.data[self.at];
        self.at += 1;
        value
    }
    pub fn i(&mut self) -> i64 {
        self.f() as i64
    }
    pub fn u(&mut self) -> usize {
        let value = self.i();
        assert!(value >= 0, "negative count at {}", self.at - 1);
        value as usize
    }
    pub fn b(&mut self) -> bool {
        self.f() != 0.0
    }
    pub fn list<T>(&mut self, mut one: impl FnMut(&mut Self) -> T) -> Vec<T> {
        let count = self.u();
        assert!(count <= self.data.len() - self.at, "list too long at {}", self.at);
        (0..count).map(|_| one(self)).collect()
    }
    pub fn floats(&mut self) -> Vec<f64> {
        self.list(|t| t.f())
    }
    pub fn ints(&mut self) -> Vec<i32> {
        self.list(|t| t.i() as i32)
    }
    pub fn text(&mut self) -> String {
        let bytes = self.list(|t| t.i() as u8);
        String::from_utf8(bytes).expect("text is not UTF-8")
    }
    pub fn array<const N: usize>(&mut self) -> [f64; N] {
        std::array::from_fn(|_| self.f())
    }
    pub fn end(&self) {
        assert!(self.at == self.data.len(), "{} numbers left over", self.data.len() - self.at);
    }
}
