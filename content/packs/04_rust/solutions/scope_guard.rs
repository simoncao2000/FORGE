use std::cell::Cell;
use std::io::{self, Read};

struct HandlePool {
    active: Cell<usize>,
    renders: Cell<usize>,
}

struct PageGuard<'a> {
    pool: &'a HandlePool,
}

impl<'a> PageGuard<'a> {
    fn open(pool: &'a HandlePool) -> Self {
        pool.active.set(pool.active.get() + 1);
        Self { pool }
    }

    fn render(&self) {
        self.pool.renders.set(self.pool.renders.get() + 1);
    }
}

impl Drop for PageGuard<'_> {
    fn drop(&mut self) {
        self.pool.active.set(self.pool.active.get().saturating_sub(1));
    }
}

fn validate_doc<'a>(raw: &'a str) -> Result<&'a str, &'static str> {
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        Err("empty_doc")
    } else {
        Ok(trimmed)
    }
}

fn extract_str(line: &str, key: &str) -> Option<String> {
    let pat = format!("\"{}\":\"", key);
    let start = line.find(&pat)? + pat.len();
    let rest = &line[start..];
    let end = rest.find('"')?;
    Some(rest[..end].to_string())
}

fn extract_str_array(line: &str, key: &str) -> Vec<String> {
    let pat = format!("\"{}\":[", key);
    let Some(pos) = line.find(&pat) else {
        return Vec::new();
    };
    let rest = &line[pos + pat.len()..];
    let Some(end) = rest.find(']') else {
        return Vec::new();
    };
    let body = rest[..end].trim();
    if body.is_empty() {
        return Vec::new();
    }
    body.split(',')
        .map(|s| s.trim().trim_matches('"').to_string())
        .collect()
}

fn run_ops(pool: &HandlePool, ops: &[String]) -> Result<(), &'static str> {
    let mut guard: Option<PageGuard<'_>> = None;
    for op in ops {
        match op.as_str() {
            "open_page" => {
                if guard.is_none() {
                    guard = Some(PageGuard::open(pool));
                }
            }
            "render" => {
                if let Some(g) = guard.as_ref() {
                    g.render();
                } else {
                    return Err("render_without_page");
                }
            }
            "close_page" => {
                guard = None;
            }
            "fail_early" => {
                return Err("aborted_render");
            }
            _ => return Err("unknown_op"),
        }
    }
    Ok(())
}

fn main() {
    let mut input = String::new();
    io::stdin().read_to_string(&mut input).expect("stdin");
    let raw_doc = extract_str(&input, "doc").unwrap_or_default();
    let ops = extract_str_array(&input, "ops");
    let pool = HandlePool {
        active: Cell::new(0),
        renders: Cell::new(0),
    };

    let doc = match validate_doc(&raw_doc) {
        Ok(d) => d,
        Err(err) => {
            println!("{{\"active_after\":0,\"error\":\"{}\",\"ok\":false}}", err);
            return;
        }
    };

    match run_ops(&pool, &ops) {
        Ok(()) => println!(
            "{{\"active_after\":{},\"doc\":\"{}\",\"ok\":true,\"renders\":{}}}",
            pool.active.get(),
            doc,
            pool.renders.get()
        ),
        Err(err) => println!(
            "{{\"active_after\":{},\"doc\":\"{}\",\"error\":\"{}\",\"ok\":false,\"renders\":{}}}",
            pool.active.get(),
            doc,
            err,
            pool.renders.get()
        ),
    }
}
