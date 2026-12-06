use std::io::{self, Read};

struct Summary<'a> {
    title: &'a str,
    len: usize,
    total: u64,
}

fn extract_str(line: &str, key: &str) -> Option<String> {
    let pat = format!("\"{}\":\"", key);
    let start = line.find(&pat)? + pat.len();
    let rest = &line[start..];
    let end = rest.find('"')?;
    Some(rest[..end].to_string())
}

fn extract_u64_array(line: &str, key: &str) -> Option<Vec<u64>> {
    let pat = format!("\"{}\":[", key);
    let start = line.find(&pat)? + pat.len();
    let rest = &line[start..];
    let end = rest.find(']')?;
    let body = rest[..end].trim();
    if body.is_empty() {
        return Some(Vec::new());
    }
    let mut out = Vec::new();
    for part in body.split(',') {
        let num = part.trim().parse::<u64>().ok()?;
        out.push(num);
    }
    Some(out)
}

fn summarize<'a>(raw_title: &'a str, counts: &[u64]) -> Result<Summary<'a>, &'static str> {
    let trimmed = raw_title.trim();
    if trimmed.is_empty() {
        return Err("empty_title");
    }
    if counts.is_empty() {
        return Err("empty_counts");
    }
    let total: u64 = counts.iter().sum();
    Ok(Summary {
        title: trimmed,
        len: trimmed.len(),
        total,
    })
}

fn main() {
    let mut input = String::new();
    io::stdin().read_to_string(&mut input).expect("stdin");
    let raw_title = extract_str(&input, "title").unwrap_or_default();
    let counts = extract_u64_array(&input, "counts");

    match counts {
        Some(vals) => match summarize(&raw_title, &vals) {
            Ok(s) => println!(
                "{{\"len\":{},\"ok\":true,\"title\":\"{}\",\"total\":{}}}",
                s.len, s.title, s.total
            ),
            Err(err) => println!("{{\"error\":\"{}\",\"ok\":false}}", err),
        },
        None => println!("{{\"error\":\"invalid_counts\",\"ok\":false}}"),
    }
}
