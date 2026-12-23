//! The random numbers of the effects, bit for bit those of Python:
//! `hashlib.md5`, `random.Random(seed).random()` and `.shuffle()`.

const S: [u32; 64] = [
    7, 12, 17, 22, 7, 12, 17, 22, 7, 12, 17, 22, 7, 12, 17, 22, 5, 9, 14, 20, 5, 9, 14, 20, 5, 9,
    14, 20, 5, 9, 14, 20, 4, 11, 16, 23, 4, 11, 16, 23, 4, 11, 16, 23, 4, 11, 16, 23, 6, 10, 15,
    21, 6, 10, 15, 21, 6, 10, 15, 21, 6, 10, 15, 21,
];

fn md5_table() -> &'static [u32; 64] {
    static TABLE: std::sync::OnceLock<[u32; 64]> = std::sync::OnceLock::new();
    TABLE.get_or_init(|| {
        std::array::from_fn(|i| (((i + 1) as f64).sin().abs() * 4294967296.0) as u32)
    })
}

/// `int(hashlib.md5(text).hexdigest()[:8], 16)`
pub fn md5_head(text: &[u8]) -> u32 {
    let k = md5_table();
    let mut message = text.to_vec();
    message.push(0x80);
    while message.len() % 64 != 56 {
        message.push(0);
    }
    message.extend_from_slice(&((text.len() as u64) * 8).to_le_bytes());
    let mut state = [0x67452301u32, 0xefcdab89, 0x98badcfe, 0x10325476];
    for block in message.chunks_exact(64) {
        let m: [u32; 16] =
            std::array::from_fn(|i| u32::from_le_bytes(block[4 * i..4 * i + 4].try_into().unwrap()));
        let [mut a, mut b, mut c, mut d] = state;
        for i in 0..64 {
            let (f, g) = match i / 16 {
                0 => ((b & c) | (!b & d), i),
                1 => ((d & b) | (!d & c), (5 * i + 1) % 16),
                2 => (b ^ c ^ d, (3 * i + 5) % 16),
                _ => (c ^ (b | !d), (7 * i) % 16),
            };
            let turned = a
                .wrapping_add(f)
                .wrapping_add(k[i])
                .wrapping_add(m[g])
                .rotate_left(S[i]);
            a = d;
            d = c;
            c = b;
            b = b.wrapping_add(turned);
        }
        for (s, v) in state.iter_mut().zip([a, b, c, d]) {
            *s = s.wrapping_add(v);
        }
    }
    state[0].swap_bytes()
}

const N: usize = 624;

/// The Mersenne Twister as Python seeds it.
pub struct Twister {
    state: [u32; N],
    at: usize,
}

impl Twister {
    pub fn new(seed: i64) -> Self {
        let seed = seed.unsigned_abs();
        let (low, high) = (seed as u32, (seed >> 32) as u32);
        let pair = [low, high];
        let key: &[u32] = if high == 0 { &pair[..1] } else { &pair };
        let mut s = [0u32; N];
        s[0] = 19650218;
        for i in 1..N {
            s[i] = 1812433253u32
                .wrapping_mul(s[i - 1] ^ (s[i - 1] >> 30))
                .wrapping_add(i as u32);
        }
        let (mut i, mut j) = (1, 0);
        for _ in 0..N {
            s[i] = (s[i] ^ (s[i - 1] ^ (s[i - 1] >> 30)).wrapping_mul(1664525))
                .wrapping_add(key[j])
                .wrapping_add(j as u32);
            i += 1;
            if i >= N {
                s[0] = s[N - 1];
                i = 1;
            }
            j = (j + 1) % key.len();
        }
        for _ in 0..N - 1 {
            s[i] = (s[i] ^ (s[i - 1] ^ (s[i - 1] >> 30)).wrapping_mul(1566083941))
                .wrapping_sub(i as u32);
            i += 1;
            if i >= N {
                s[0] = s[N - 1];
                i = 1;
            }
        }
        s[0] = 0x80000000;
        Twister { state: s, at: 0 }
    }

    pub fn next(&mut self) -> u32 {
        // One number at a time instead of all 624: mostly two are needed.
        let s = &mut self.state;
        let i = self.at;
        let y = (s[i] & 0x80000000) | (s[(i + 1) % N] & 0x7fffffff);
        let turned = s[(i + 397) % N] ^ (y >> 1) ^ if y & 1 == 1 { 0x9908b0df } else { 0 };
        s[i] = turned;
        self.at = (i + 1) % N;
        let mut y = turned;
        y ^= y >> 11;
        y ^= (y << 7) & 0x9d2c5680;
        y ^= (y << 15) & 0xefc60000;
        y ^ (y >> 18)
    }

    /// `random.Random(seed).random()`
    pub fn random(&mut self) -> f64 {
        let a = (self.next() >> 5) as f64;
        let b = (self.next() >> 6) as f64;
        (a * 67108864.0 + b) * (1.0 / 9007199254740992.0)
    }

    fn below(&mut self, n: u32) -> u32 {
        let bits = 32 - n.leading_zeros();
        loop {
            let r = self.next() >> (32 - bits);
            if r < n {
                return r;
            }
        }
    }

    /// `rng.shuffle(list(range(count)))`
    pub fn shuffled(&mut self, count: usize) -> Vec<usize> {
        let mut numbers: Vec<usize> = (0..count).collect();
        for i in (1..count).rev() {
            let j = self.below(i as u32 + 1) as usize;
            numbers.swap(i, j);
        }
        numbers
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    // Expected values: Python 3.13.
    #[test]
    fn md5_as_python() {
        assert_eq!(md5_head(b""), 0xd41d8cd9);
        assert_eq!(md5_head(b"Bar 1_seg3_17"), MD5_BAR);
        assert_eq!(md5_head(&[b'x'; 100]), MD5_LONG);
    }

    #[test]
    fn twister_as_python() {
        assert_eq!(Twister::new(12345).random(), 0.41661987254534116);
        assert_eq!(Twister::new(1 << 40).random(), BIG);
        assert_eq!(Twister::new(3500).shuffled(12), SHUFFLED);
    }
    include!("expected.in");
}
