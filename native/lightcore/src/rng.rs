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
const M: usize = 397;

/// What seeding starts from, the same for every seed.
fn start() -> &'static [u32; N] {
    static START: std::sync::OnceLock<[u32; N]> = std::sync::OnceLock::new();
    START.get_or_init(|| {
        let mut s = [0u32; N];
        s[0] = 19650218;
        for i in 1..N {
            s[i] = 1812433253u32
                .wrapping_mul(s[i - 1] ^ (s[i - 1] >> 30))
                .wrapping_add(i as u32);
        }
        s
    })
}

fn tempered(mut y: u32) -> u32 {
    y ^= y >> 11;
    y ^= (y << 7) & 0x9d2c5680;
    y ^= (y << 15) & 0xefc60000;
    y ^ (y >> 18)
}

fn turned(now: u32, next: u32, far: u32) -> u32 {
    let y = (now & 0x80000000) | (next & 0x7fffffff);
    far ^ (y >> 1) ^ if y & 1 == 1 { 0x9908b0df } else { 0 }
}

fn unit(a: u32, b: u32) -> f64 {
    ((a >> 5) as f64 * 67108864.0 + (b >> 6) as f64) * (1.0 / 9007199254740992.0)
}

/// `random.Random(seed).random()` for eight seeds side by side, with the
/// wide instructions of the processor if it has them.
pub fn first_random(seeds: &[u32; 8]) -> [f64; 8] {
    #[cfg(target_arch = "x86_64")]
    {
        #[target_feature(enable = "avx2")]
        fn avx2(seeds: &[u32; 8]) -> [f64; 8] {
            eight(seeds)
        }
        #[target_feature(enable = "sse4.1")]
        fn sse41(seeds: &[u32; 8]) -> [f64; 8] {
            eight(seeds)
        }
        // Safe: only called where the processor has them.
        if is_x86_feature_detected!("avx2") {
            return unsafe { avx2(seeds) };
        }
        if is_x86_feature_detected!("sse4.1") {
            return unsafe { sse41(seeds) };
        }
    }
    eight(seeds)
}

#[inline(always)]
fn eight(seeds: &[u32; 8]) -> [f64; 8] {
    type Eight = [u32; 8];
    #[inline(always)]
    fn step(own: Eight, before: Eight, factor: u32, add: &Eight) -> Eight {
        let mut out = [0; 8];
        for k in 0..8 {
            let mixed = (before[k] ^ (before[k] >> 30)).wrapping_mul(factor);
            out[k] = (own[k] ^ mixed).wrapping_add(add[k]);
        }
        out
    }
    let start = start();
    let mut s = [[0u32; 8]; N];
    // One word of seed, so its number in the key is always 0.
    let mut before = [start[0]; 8];
    for i in 1..N {
        before = step([start[i]; 8], before, 1664525, seeds);
        s[i] = before;
    }
    before = step(s[1], before, 1664525, seeds);
    s[1] = before;
    for i in 2..N {
        before = step(s[i], before, 1566083941, &[(i as u32).wrapping_neg(); 8]);
        s[i] = before;
    }
    s[1] = step(s[1], before, 1566083941, &[u32::MAX; 8]);
    std::array::from_fn(|k| {
        let a = turned(0x80000000, s[1][k], s[M][k]);
        let b = turned(s[1][k], s[2][k], s[M + 1][k]);
        unit(tempered(a), tempered(b))
    })
}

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
        let mut s = *start();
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
        // One number at a time instead of all 624: mostly few are needed.
        let (s, i) = (&mut self.state, self.at);
        s[i] = turned(s[i], s[(i + 1) % N], s[(i + M) % N]);
        self.at = (i + 1) % N;
        tempered(s[i])
    }

    /// `random.Random(seed).random()`
    pub fn random(&mut self) -> f64 {
        unit(self.next(), self.next())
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
        let mut big = Twister::new(1 << 40);
        assert_eq!(big.random(), BIG);
        let seeds = [12345, 0, 1, u32::MAX, 77, 78, 79, 3500];
        assert_eq!(first_random(&seeds), EIGHT);
        assert_eq!(Twister::new(3500).shuffled(12), SHUFFLED);
    }
    include!("expected.in");
}
#[cfg(test)]
mod speed {
    use super::*;
    #[test]
    #[ignore]
    fn speed() {
        let t = std::time::Instant::now();
        let mut x = 0.0;
        for i in 0..2000u32 { x += first_random(&[i; 8])[3]; }
        println!("eight {:?}", t.elapsed() / 2000);
        let t = std::time::Instant::now();
        for i in 0..2000 { x += Twister::new(i).next() as f64; }
        println!("one {:?}", t.elapsed() / 2000);
        let t = std::time::Instant::now();
        for i in 0..2000 { x += md5_head(format!("abc_seg{i}_4").as_bytes()) as f64; }
        println!("md5 {:?} {x}", t.elapsed() / 2000);
    }
}
