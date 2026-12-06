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
        if s.len() < 2 || !s.starts_with('"') || !s.ends_with('"') {
            return None;
        }
        out.push(s[1..s.len() - 1].to_string());
    }
    Some(out)
}

fn parse_budget_and_sum(budget_str: &str, items: &[String]) -> Result<(u64, u64, bool), &'static str> {
    let budget = budget_str
        .trim()
        .parse::<u64>()
        .map_err(|_| "invalid_number")?;
    let mut sum: u64 = 0;
    for item in items {
        let val = item.trim().parse::<u64>().map_err(|_| "invalid_number")?;
        sum = sum.checked_add(val).ok_or("overflow")?;
    }
    Ok((budget, sum, sum <= budget))
}

fn main() {
    let mut input = String::new();
    io::stdin().read_to_string(&mut input).expect("stdin");
    let budget_str = extract_str(&input, "budget_str").unwrap_or_default();
    let items = extract_str_array(&input, "items").unwrap_or_default();

    match parse_budget_and_sum(&budget_str, &items) {
        Ok((budget, sum, fits)) => println!(
            "{{\"budget\":{},\"fits\":{},\"ok\":true,\"sum\":{}}}",
            budget, fits, sum
        ),
        Err(err) => println!("{{\"error\":\"{}\",\"ok\":false}}", err),
    }
}
