//! The meshes of a 3MF's `.model` files: inflated on one thread, cut into pieces on a second, turned into numbers on the rest.
//!
//! Only what is inside `<vertices>` and `<triangles>` is read here, and only in the plain shape every slicer writes. Everything
//! else (objects, components, colours, the build plate) goes back to the hub as XML, with `<_bulk k="n"/>` where block n was, so
//! there is one reader of what a 3MF MEANS and it is the hub's. Anything unusual inside a block is not guessed at: the whole
//! file is handed back (`Stop::Unusual`) and the hub reads it its own way, which also words the refusal of a damaged file.
use memchr::memmem;
use rustc_hash::FxHashMap;
use std::collections::BTreeMap;
use std::fs::File;
use std::io::{Read, Seek, SeekFrom};
use std::sync::atomic::{AtomicBool, Ordering::Relaxed};
use std::sync::mpsc::{sync_channel, Receiver, SyncSender};
use std::sync::{Arc, Mutex};

#[derive(Debug)]
pub enum Stop {
    /// Not a shape this reader knows, or not readable: the hub's own reader decides.
    Unusual(String),
    /// More triangles than the caller allows.
    TooMany,
}
pub type Res<T> = Result<T, Stop>;

pub fn unusual<T>(why: impl Into<String>) -> Res<T> {
    Err(Stop::Unusual(why.into()))
}

/// Where one zip entry's bytes are, as the hub's zip reader says.
pub struct Entry {
    pub start: u64,
    pub packed: u64,
    pub size: u64,
    pub crc: u32,
    pub deflated: bool,
}

/// A triangle's own colour selectors: `pid`, `p1`, `paint_color`, as written.
pub type Attr = [Option<Box<str>>; 3];

/// A long list in equal chunks. It grows without ever being copied to a bigger place, so while it is made it takes the memory
/// it needs and not twice that.
pub struct Long<T> {
    chunks: Vec<Vec<T>>,
    len: usize,
}

const EACH: usize = 1 << 16;

impl<T: Copy> Long<T> {
    fn new() -> Self {
        Long { chunks: Vec::new(), len: 0 }
    }
    fn extend(&mut self, mut more: &[T]) {
        self.len += more.len();
        while !more.is_empty() {
            if self.chunks.last().is_none_or(|c| c.len() == EACH) {
                self.chunks.push(Vec::with_capacity(EACH));
            }
            let last = self.chunks.last_mut().unwrap(); // just made, if there was none
            let (now, later) = more.split_at(more.len().min(EACH - last.len()));
            last.extend_from_slice(now);
            more = later;
        }
    }
    #[inline(always)]
    pub fn get(&self, i: usize) -> T {
        self.chunks[i / EACH][i % EACH]
    }
    pub fn len(&self) -> usize {
        self.len
    }
    pub fn iter(&self) -> impl Iterator<Item = &T> {
        self.chunks.iter().flatten()
    }
    pub fn chunks(&self) -> &[Vec<T>] {
        &self.chunks
    }
}

pub enum Block {
    Vertices(Long<[f64; 3]>),
    /// The corners, and each triangle's index into `Found::attrs` (None: every one is 0, no selector of its own).
    Triangles(Long<[i32; 3]>, Option<Long<u32>>),
}

#[derive(Default)]
pub struct Found {
    pub blocks: Vec<Block>,
    pub attrs: Vec<Attr>,
    /// What is left of each entry's XML.
    pub rest: Vec<Vec<u8>>,
}

const CHUNK: usize = 4 << 20;
/// The XML outside the meshes is a few KB in a real file; past this the meshes are not where this reader looks for them.
const REST_MAX: usize = 32 << 20;

struct Job {
    seq: usize,
    block: usize,
    triangles: bool,
    text: Vec<u8>,
}

enum Piece {
    Vertices(Vec<[f64; 3]>),
    Triangles(Vec<[i32; 3]>, Option<Vec<u32>>, Vec<Attr>),
}

/// The parsed pieces put together in the file's order, each as soon as the ones before it are in, and then freed.
struct Assembly {
    found: Found,
    /// The selectors, numbered in the order the file first uses them.
    numbers: FxHashMap<Attr, u32>,
    next: usize,
    early: BTreeMap<usize, (usize, Piece)>,
    triangles: usize,
}

impl Assembly {
    fn new() -> Assembly {
        let none: Attr = [None, None, None];
        let found = Found { attrs: vec![none.clone()], ..Found::default() };
        Assembly { found, numbers: FxHashMap::from_iter([(none, 0)]), next: 0, early: BTreeMap::new(), triangles: 0 }
    }

    fn take(&mut self, seq: usize, block: usize, piece: Piece) {
        self.early.insert(seq, (block, piece));
        while let Some((block, piece)) = self.early.remove(&self.next) {
            self.next += 1;
            self.append(block, piece);
        }
    }

    /// Every block up to and including `block` exists, an empty one too.
    fn append(&mut self, block: usize, piece: Piece) {
        let blocks = &mut self.found.blocks;
        debug_assert!(block < blocks.len());
        match (&mut blocks[block], piece) {
            (Block::Vertices(v), Piece::Vertices(more)) => v.extend(&more),
            (Block::Triangles(t, a), Piece::Triangles(more, selectors, own)) => {
                let attrs = &mut self.found.attrs;
                let to: Vec<u32> = own
                    .into_iter()
                    .map(|a| {
                        *self.numbers.entry(a).or_insert_with_key(|a| {
                            attrs.push(a.clone());
                            attrs.len() as u32 - 1
                        })
                    })
                    .collect();
                if selectors.is_some() || a.is_some() {
                    let a = a.get_or_insert_with(|| {
                        let mut a = Long::new();
                        a.extend(&vec![0; t.len()]);
                        a
                    });
                    match selectors {
                        Some(own) => a.extend(&own.iter().map(|&k| to[k as usize]).collect::<Vec<_>>()),
                        None => a.extend(&vec![0; more.len()]),
                    }
                }
                self.triangles += more.len();
                t.extend(&more);
            }
            _ => unreachable!("a piece knows which kind of block it was cut from"),
        }
    }
}

pub fn read(path: &str, entries: &[Entry], limit: usize) -> Res<Found> {
    let stop = AtomicBool::new(false);
    let all = Mutex::new(Assembly::new());
    let failed: Mutex<Option<Stop>> = Mutex::new(None);
    let fail = |s: Stop| {
        failed.lock().unwrap().get_or_insert(s);
        stop.store(true, Relaxed);
    };
    let (job_tx, job_rx) = sync_channel::<Job>(8);
    // Owned by the workers alone: if every one of them is gone the queue is closed, and nobody waits on it for ever.
    let job_rx = Arc::new(Mutex::new(job_rx));
    let workers = rayon::current_num_threads().clamp(1, 16);
    std::thread::scope(|s| {
        for _ in 0..workers {
            let (job_rx, all, stop, fail) = (Arc::clone(&job_rx), &all, &stop, &fail);
            s.spawn(move || loop {
                let Ok(job) = ({ job_rx.lock().unwrap().recv() }) else { return };
                if stop.load(Relaxed) {
                    continue; // keep taking, so nobody waits on a full queue
                }
                match parse(&job) {
                    Ok(p) => {
                        let mut all = all.lock().unwrap();
                        all.take(job.seq, job.block, p);
                        if all.triangles > limit {
                            fail(Stop::TooMany);
                        }
                    }
                    Err(e) => fail(e),
                }
            });
        }
        drop(job_rx);
        let mut cutter = Cutter { jobs: job_tx, seq: 0, block: 0, all: &all };
        // The next few entries are inflated while this one is read: a project with an entry per part is then not one long queue.
        let mut ahead = std::collections::VecDeque::new();
        let mut todo = entries.iter();
        loop {
            while ahead.len() < 4 {
                let Some(e) = todo.next() else { break };
                let (tx, rx) = sync_channel::<Res<Vec<u8>>>(2);
                let stop = &stop;
                s.spawn(move || {
                    if let Err(e) = inflate(path, e, &tx, stop) {
                        let _ = tx.send(Err(e));
                    }
                });
                ahead.push_back((rx, e));
            }
            let Some((rx, e)) = ahead.pop_front() else { break };
            match cutter.entry(rx, e) {
                Ok(rest) => all.lock().unwrap().found.rest.push(rest),
                Err(e) => {
                    fail(e);
                    break;
                }
            }
        }
    });
    match failed.into_inner().unwrap() {
        Some(s) => Err(s),
        None => Ok(all.into_inner().unwrap().found),
    }
}

fn inflate(path: &str, e: &Entry, out: &SyncSender<Res<Vec<u8>>>, stop: &AtomicBool) -> Res<()> {
    let bad = |e: std::io::Error| Stop::Unusual(format!("reading failed: {e}"));
    let mut f = File::open(path).map_err(bad)?;
    f.seek(SeekFrom::Start(e.start)).map_err(bad)?;
    let mut f = std::io::BufReader::with_capacity(1 << 20, f.take(e.packed));
    let mut plain: Box<dyn Read> =
        if e.deflated { Box::new(flate2::bufread::DeflateDecoder::new(&mut f)) } else { Box::new(&mut f) };
    loop {
        // One byte past the promised size would be the CRC check's problem; a runaway stream must not be.
        let mut chunk = Vec::with_capacity(CHUNK);
        let n = (&mut plain).take(CHUNK as u64).read_to_end(&mut chunk).map_err(bad)?;
        if n == 0 || stop.load(Relaxed) || out.send(Ok(chunk)).is_err() {
            return Ok(());
        }
    }
}

struct Cutter<'a> {
    jobs: SyncSender<Job>,
    seq: usize,
    /// The number of the block being cut.
    block: usize,
    all: &'a Mutex<Assembly>,
}

const OPEN: [&[u8]; 2] = [b"<vertices>", b"<triangles>"];
const CLOSE: [&[u8]; 2] = [b"</vertices>", b"</triangles>"];

impl Cutter<'_> {
    /// Sends the inside of every mesh block to the workers, a piece at a time and never cutting an element in two. Returns
    /// the rest of the XML.
    fn entry(&mut self, from: Receiver<Res<Vec<u8>>>, e: &Entry) -> Res<Vec<u8>> {
        let open = OPEN.map(memmem::Finder::new);
        let close = CLOSE.map(memmem::Finder::new);
        let mut rest: Vec<u8> = Vec::new();
        let mut held: Vec<u8> = Vec::new();
        let mut inside: Option<usize> = None;
        let mut crc = crc32fast::Hasher::new();
        let mut size = 0u64;
        for chunk in from {
            let chunk = chunk?;
            crc.update(&chunk);
            size += chunk.len() as u64;
            if size > e.size {
                return unusual("an entry is longer than the zip says");
            }
            let buf = if held.is_empty() {
                chunk
            } else {
                held.extend_from_slice(&chunk);
                std::mem::take(&mut held)
            };
            let mut at = 0;
            loop {
                match inside {
                    None => {
                        let text = &buf[at..];
                        let first = (0..2).filter_map(|k| open[k].find(text).map(|i| (i, k))).min();
                        let Some((i, k)) = first else {
                            // An opening tag may be cut in two by the chunk: keep the last few bytes.
                            let cut = text.len().saturating_sub(16);
                            rest.extend_from_slice(&text[..cut]);
                            held = text[cut..].to_vec();
                            break;
                        };
                        rest.extend_from_slice(&text[..i + OPEN[k].len()]);
                        at += i + OPEN[k].len();
                        let blocks = &mut self.all.lock().unwrap().found.blocks;
                        self.block = blocks.len();
                        rest.extend_from_slice(format!("<_bulk k=\"{}\"/>", self.block).as_bytes());
                        blocks.push(if k == 1 { Block::Triangles(Long::new(), None) } else { Block::Vertices(Long::new()) });
                        inside = Some(k);
                    }
                    Some(k) => {
                        // Every piece but the last few of a block has no closing tag in it, so this looks at it once.
                        let text = &buf[at..];
                        if let Some(end) = close[k].find(text) {
                            self.send(k, text[..end].to_vec())?;
                            at += end;
                            inside = None;
                        } else {
                            let cut = memchr::memrchr(b'>', text).map_or(0, |i| i + 1);
                            if text.len() - cut > CHUNK {
                                return unusual("an element longer than any slicer writes");
                            }
                            held = text[cut..].to_vec();
                            if at == 0 {
                                let mut whole = buf;
                                whole.truncate(cut);
                                self.send(k, whole)?;
                            } else {
                                self.send(k, text[..cut].to_vec())?;
                            }
                            break;
                        }
                    }
                }
            }
            if rest.len() > REST_MAX {
                return unusual("its meshes are not written the usual way");
            }
        }
        if inside.is_some() {
            return unusual("a mesh with no end");
        }
        if size != e.size || crc.finalize() != e.crc {
            return unusual("an entry does not match its checksum");
        }
        rest.extend(held);
        Ok(rest)
    }

    fn send(&mut self, k: usize, text: Vec<u8>) -> Res<()> {
        if !text.is_empty() {
            let job = Job { seq: self.seq, block: self.block, triangles: k == 1, text };
            if self.jobs.send(job).is_err() {
                return unusual("nothing is left to read the pieces");
            }
            self.seq += 1;
        }
        Ok(())
    }
}

// ---- the elements themselves --------------------------------------------------------------------------------------
struct Cursor<'a> {
    s: &'a [u8],
    i: usize,
}

impl<'a> Cursor<'a> {
    #[inline(always)]
    fn space(&mut self) -> bool {
        let from = self.i;
        while self.i < self.s.len() && matches!(self.s[self.i], b' ' | b'\n' | b'\r' | b'\t') {
            self.i += 1;
        }
        self.i > from
    }

    #[inline(always)]
    fn eat(&mut self, what: &[u8]) -> bool {
        let yes = self.s[self.i..].starts_with(what);
        if yes {
            self.i += what.len();
        }
        yes
    }

    /// ` name="value"`, or None at the `/>` that ends the element.
    #[inline(always)]
    fn attribute(&mut self) -> Res<Option<(&'a [u8], &'a [u8])>> {
        let spaced = self.space();
        if self.eat(b"/>") {
            return Ok(None);
        }
        let from = self.i;
        while self.i < self.s.len() && (self.s[self.i].is_ascii_alphanumeric() || self.s[self.i] == b'_') {
            self.i += 1;
        }
        let name = &self.s[from..self.i];
        if !spaced || name.is_empty() || name[0].is_ascii_digit() || !self.eat(b"=\"") {
            return unusual("an element not written the usual way");
        }
        let from = self.i;
        while self.i < self.s.len() && self.s[self.i] != b'"' {
            if matches!(self.s[self.i], 0..=0x1f | b'<' | b'&' | 0x7f..) {
                return unusual("an attribute not written the usual way");
            }
            self.i += 1;
        }
        let value = &self.s[from..self.i];
        if !self.eat(b"\"") {
            return unusual("an attribute with no end");
        }
        Ok(Some((name, value)))
    }
}

const TENS: [f64; 23] = [
    1e0, 1e1, 1e2, 1e3, 1e4, 1e5, 1e6, 1e7, 1e8, 1e9, 1e10, 1e11, 1e12, 1e13, 1e14, 1e15, 1e16, 1e17, 1e18, 1e19, 1e20, 1e21,
    1e22,
];

/// A decimal number, exactly as a correct parser reads it: a short one by one exact division, any other by the library.
#[inline(always)]
fn number(s: &[u8]) -> Option<f64> {
    let (neg, d) = match s {
        [b'-', d @ ..] => (true, d),
        d => (false, d),
    };
    let (mut whole, mut places, mut digits, mut dot) = (0u64, 0usize, 0usize, false);
    for &b in d {
        match b {
            b'0'..=b'9' if digits < 18 => {
                whole = whole * 10 + (b - b'0') as u64;
                digits += 1;
                places += dot as usize;
            }
            b'.' if !dot => dot = true,
            _ => return slow_number(s),
        }
    }
    if digits == 0 || whole >= 1 << 53 {
        return slow_number(s);
    }
    let x = whole as f64 / TENS[places];
    Some(if neg { -x } else { x })
}

#[cold]
fn slow_number(s: &[u8]) -> Option<f64> {
    if !s.iter().all(|b| matches!(b, b'0'..=b'9' | b'.' | b'-' | b'+' | b'e' | b'E')) {
        return None; // "inf", "nan", "1_000": Python has its own opinion of these
    }
    std::str::from_utf8(s).ok()?.parse().ok().filter(|x: &f64| x.is_finite())
}

#[inline(always)]
fn whole(s: &[u8]) -> Option<i32> {
    let (neg, d) = match s {
        [b'-', d @ ..] => (true, d),
        d => (false, d),
    };
    if d.is_empty() || d.len() > 9 {
        return None;
    }
    let mut n = 0i32;
    for &b in d {
        if !b.is_ascii_digit() {
            return None;
        }
        n = n * 10 + (b - b'0') as i32;
    }
    Some(if neg { -n } else { n })
}

fn parse(job: &Job) -> Res<Piece> {
    let mut c = Cursor { s: &job.text, i: 0 };
    if !job.triangles {
        // Room for the shortest element there can be: never grown (a copy), and room not used is never real memory.
        let mut out: Vec<[f64; 3]> = Vec::with_capacity(job.text.len() / 27 + 1);
        loop {
            c.space();
            if c.i == c.s.len() {
                return Ok(Piece::Vertices(out));
            }
            if !c.eat(b"<vertex") {
                return unusual("something other than a vertex among the vertices");
            }
            let mut p = [None; 3];
            while let Some((name, value)) = c.attribute()? {
                let k = match name {
                    b"x" => 0,
                    b"y" => 1,
                    b"z" => 2,
                    _ => return unusual("a vertex with an attribute it does not know"),
                };
                let x = number(value);
                if x.is_none() || p[k].is_some() {
                    return unusual("a vertex with no usable position");
                }
                p[k] = x;
            }
            let [Some(x), Some(y), Some(z)] = p else { return unusual("a vertex with no usable position") };
            out.push([x, y, z]);
        }
    }
    let mut out: Vec<[i32; 3]> = Vec::with_capacity(job.text.len() / 32 + 1);
    let mut selectors: Option<Vec<u32>> = None;
    let mut own: Vec<Attr> = vec![[None, None, None]];
    let mut numbers: FxHashMap<[Option<&[u8]>; 3], u32> = FxHashMap::default();
    numbers.insert([None; 3], 0);
    let mut last = ([None; 3], 0u32);
    loop {
        c.space();
        if c.i == c.s.len() {
            return Ok(Piece::Triangles(out, selectors, own));
        }
        if !c.eat(b"<triangle") {
            return unusual("something other than a triangle among the triangles");
        }
        let mut t = [None; 3];
        let mut a: [Option<&[u8]>; 3] = [None; 3];
        let mut others: [&[u8]; 6] = [b""; 6];
        let mut many = 0;
        while let Some((name, value)) = c.attribute()? {
            let corner = match name {
                b"v1" => 0,
                b"v2" => 1,
                b"v3" => 2,
                _ => 3,
            };
            if corner < 3 {
                let v = whole(value);
                if v.is_none() || t[corner].is_some() {
                    return unusual("a triangle with no usable corner");
                }
                t[corner] = v;
                continue;
            }
            if many == others.len() || others[..many].contains(&name) {
                return unusual("a triangle with repeated or many attributes");
            }
            others[many] = name;
            many += 1;
            match name {
                b"pid" => a[0] = Some(value),
                b"p1" => a[1] = Some(value),
                b"paint_color" => a[2] = Some(value),
                _ => {}
            }
        }
        let [Some(v1), Some(v2), Some(v3)] = t else { return unusual("a triangle with no usable corner") };
        if a != last.0 {
            let k = match numbers.get(&a) {
                Some(&k) => k,
                None => {
                    own.push(a.map(|v| v.map(|v| String::from_utf8_lossy(v).into())));
                    numbers.insert(a, own.len() as u32 - 1);
                    own.len() as u32 - 1
                }
            };
            last = (a, k);
        }
        if last.1 != 0 || selectors.is_some() {
            selectors.get_or_insert_with(|| vec![0; out.len()]).push(last.1);
        }
        out.push([v1, v2, v3]);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn job(text: &str, triangles: bool) -> Res<Piece> {
        parse(&Job { seq: 0, block: 0, triangles, text: text.as_bytes().to_vec() })
    }

    #[test]
    fn numbers_are_read_exactly() {
        for s in ["0", "-0.0", "1.5", "-145.835266", "123456789.123456789", "1e-3", "0.1", "9007199254740993", "3.", ".5", "1E+2",
            "0.000000000000000000000012345", "123456789012345678901234567890"]
        {
            assert_eq!(number(s.as_bytes()).unwrap().to_bits(), s.parse::<f64>().unwrap().to_bits(), "{s}");
        }
        for s in ["", "-", "nan", "inf", "1_0", "0x1", "1..2", " 1", "1e999"] {
            assert!(number(s.as_bytes()).is_none(), "{s}");
        }
    }

    #[test]
    fn an_unusual_element_is_handed_back_not_guessed_at() {
        for s in ["<vertex x=\"1\" y=\"2\"/>", "<vertex x='1' y='2' z='3'/>", "<vertex x=\"1\" x=\"1\" y=\"2\" z=\"3\"/>",
            "<vertex x=\"1\" y=\"2\" z=\"3\"></vertex>", "<!-- x --><vertex x=\"1\" y=\"2\" z=\"3\"/>", "<vertex x=\"1\"y=\"2\" z=\"3\"/>",
            "<vertex x=\"1\" y=\"2\" z=\"3\"/> hello", "<vertexx=\"1\" y=\"2\" z=\"3\"/>"]
        {
            assert!(matches!(job(s, false), Err(Stop::Unusual(_))), "{s}");
        }
        for s in ["<triangle v1=\"0\" v2=\"1\"/>", "<triangle v1=\"0\" v2=\"1\" v3=\"2\" p1=\"1\" p1=\"1\"/>",
            "<triangle v1=\"0\" v2=\"1\" v3=\"99999999999\"/>", "<triangle v1=\"0\" v2=\"1\" v3=\"2\" pid=\"&amp;\"/>"]
        {
            assert!(matches!(job(s, true), Err(Stop::Unusual(_))), "{s}");
        }
    }

    #[test]
    fn with_no_worker_left_the_reading_stops() {
        let (jobs, gone) = sync_channel::<Job>(0);
        drop(gone);
        let all = Mutex::new(Assembly::new());
        let (tx, rx) = sync_channel(1);
        tx.send(Ok(b"<vertices><vertex x=\"1\" y=\"2\" z=\"3\"/></vertices>".to_vec())).unwrap();
        drop(tx);
        let mut cutter = Cutter { jobs, seq: 0, block: 0, all: &all };
        let e = Entry { start: 0, packed: 0, size: 100, crc: 0, deflated: false };
        assert!(matches!(cutter.entry(rx, &e), Err(Stop::Unusual(why)) if why.contains("nothing is left")));
    }

    #[test]
    fn selectors_start_where_they_start() {
        let Ok(Piece::Triangles(t, Some(a), own)) = job(
            "<triangle v1=\"0\" v2=\"1\" v3=\"2\"/>\n<triangle v3=\"2\" v2=\"1\" v1=\"3\" paint_color=\"8\" paint_seam=\"4\" />", true)
        else {
            panic!()
        };
        assert_eq!((t, a), (vec![[0, 1, 2], [3, 1, 2]], vec![0, 1]));
        assert_eq!(own[1][2].as_deref(), Some("8"));
    }
}
