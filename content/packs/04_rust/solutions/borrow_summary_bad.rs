// Intentionally invalid Rust code demonstrating moved-value borrow error (E0382).
fn consume_title(title: String) -> usize {
    title.len()
}

fn main() {
    let title = String::from("pdf-viewer");
    let len = consume_title(title);
    // Compile error: `title` was moved above and cannot be borrowed here!
    println!("{{\"len\":{},\"title\":\"{}\"}}", len, title);
}
