use std::io::{self, Read};

fn extract_str(line: &str, key: &str) -> Option<String> {
    let pat = format!("\"{}\":\"", key);
    let start = line.find(&pat)? + pat.len();
    let rest = &line[start..];
    let end = rest.find('"')?;
    Some(rest[..end].to_string())
}

fn extract_str_array(line: &str, key: &str) -> Option<Vec<String>> {
    let pat = format!("\"{}\":[", key);
    let start = line.find(&pat)? + pat.len();
    let rest = &line[start..];
    let end = rest.find(']')?;
    let body = rest[..end].trim();
    if body.is_empty() {
        return Some(Vec::new());
    }
    let mut out = Vec::new();
    for raw in body.split(',') {
        let s = raw.trim();
        out.push(s.trim_matches('"').to_string());
    }
    Some(out)
}

fn main() {
    let mut input = String::new();
    io::stdin().read_to_string(&mut input).expect("stdin");
    let budget_str = extract_str(&input, "budget_str").unwrap_or_default();
    let items = extract_str_array(&input, "items").unwrap_or_default();
    // Bug: `.unwrap()` panics on non-numeric input instead of returning structured JSON error!
    let budget = budget_str.trim().parse::<u64>().unwrap();
    let sum: u64 = items.iter().map(|s| s.trim().parse::<u64>().unwrap()).sum();
    println!(
        "{{\"budget\":{},\"fits\":{},\"ok\":true,\"sum\":{}}}",
        budget,
        sum <= budget,
        sum
    );
}
