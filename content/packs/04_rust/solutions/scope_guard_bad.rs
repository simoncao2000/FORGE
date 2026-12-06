use std::io::{self, Read};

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
    rest[..end]
        .split(',')
        .map(|s| s.trim().trim_matches('"').to_string())
        .filter(|s| !s.is_empty())
        .collect()
}

fn main() {
    let mut input = String::new();
    io::stdin().read_to_string(&mut input).expect("stdin");
    let raw_doc = extract_str(&input, "doc").unwrap_or_default();
    let doc = raw_doc.trim();
    let ops = extract_str_array(&input, "ops");
    // Bug: manual counter without Drop leaks active handles on early failure or missing close_page!
    let mut active: usize = 0;
    let mut renders: usize = 0;
    for op in &ops {
        if op == "open_page" {
            active += 1;
        } else if op == "render" {
            renders += 1;
        } else if op == "close_page" {
            active = active.saturating_sub(1);
        } else if op == "fail_early" {
            println!(
                "{{\"active_after\":{},\"doc\":\"{}\",\"error\":\"aborted_render\",\"ok\":false,\"renders\":{}}}",
                active, doc, renders
            );
            return;
        }
    }
    println!(
        "{{\"active_after\":{},\"doc\":\"{}\",\"ok\":true,\"renders\":{}}}",
        active, doc, renders
    );
}
