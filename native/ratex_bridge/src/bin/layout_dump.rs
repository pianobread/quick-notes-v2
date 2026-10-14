//! Prints the layout-tree JSON (`ratex_layout_json`) for equations, so it can
//! be inspected, validated with `tools/check_layout_json.py`, or pasted back.
//!
//!   layout_dump                         # the built-in sample equations
//!   layout_dump '\frac{a}{b}' 'x^2'     # specific equations
//!   layout_dump --inline '...'          # text style instead of display style
//!   layout_dump --tree '...'            # human-readable outline instead of JSON
//!   layout_dump --file corpus.txt       # one equation per line
//!   layout_dump --font-size 100 --padding 2 '...'
//!
//! Output is one JSON document per line (JSON Lines) unless --tree is given.

use quick_notes_ratex_bridge::layout_json;
use serde_json::Value;

const SAMPLES: &[&str] = &[
    r"\frac{a}{b}",
    r"x^2_i",
    r"\sqrt[3]{x+1}",
    r"\begin{pmatrix} a & b \\ c & d \end{pmatrix}",
    r"\sum_{i=0}^n",
    r"\left( \right)",
];

fn slice(chars: &[char], r: &Value) -> String {
    match r.as_array() {
        Some(a) if a.len() == 2 => {
            let (s, e) = (a[0].as_u64().unwrap() as usize, a[1].as_u64().unwrap() as usize);
            chars[s.min(chars.len())..e.min(chars.len())].iter().collect()
        }
        _ => "-".into(),
    }
}

fn outline(n: &Value, chars: &[char], depth: usize, out: &mut String) {
    let f = |k: &str| n[k].as_f64().unwrap_or(0.0);
    out.push_str(&format!(
        "{}{}{}{} src={:?} \"{}\"  rect[x={:.3} y={:.3} w={:.3} h={:.3} d={:.3}]\n",
        "  ".repeat(depth),
        n["kind"].as_str().unwrap_or("?"),
        n["role"].as_str().map(|r| format!(" ({r})")).unwrap_or_default(),
        n["node"].as_str().map(|r| format!(" <{r}>")).unwrap_or_default(),
        n["src"],
        slice(chars, &n["src"]),
        f("x"), f("y"), f("w"), f("h"), f("d"),
    ));
    if let Some(cs) = n["children"].as_array() {
        for c in cs {
            outline(c, chars, depth + 1, out);
        }
    }
}

fn main() {
    let mut display = true;
    let mut tree = false;
    let mut font_size = 100.0;
    let mut padding = 2.0;
    let mut inputs: Vec<String> = Vec::new();
    let mut args = std::env::args().skip(1);
    while let Some(a) = args.next() {
        match a.as_str() {
            "--inline" => display = false,
            "--tree" => tree = true,
            "--file" => {
                let path = args.next().expect("--file needs a path");
                let text = std::fs::read_to_string(&path).expect("cannot read corpus file");
                inputs.extend(text.lines().filter(|l| !l.trim().is_empty()).map(|l| l.to_string()));
            }
            "--font-size" => font_size = args.next().and_then(|v| v.parse().ok()).unwrap_or(100.0),
            "--padding" => padding = args.next().and_then(|v| v.parse().ok()).unwrap_or(2.0),
            _ => inputs.push(a),
        }
    }
    if inputs.is_empty() {
        inputs = SAMPLES.iter().map(|s| s.to_string()).collect();
    }
    let mut failed = false;
    let lenient = std::env::var("LAYOUT_DUMP_LENIENT").is_ok(); // corpus runs: parse errors are expected
    for latex in inputs {
        match layout_json(&latex, display, font_size, padding) {
            Ok(json) => {
                if tree {
                    let v: Value = serde_json::from_str(&json).unwrap();
                    let chars: Vec<char> = latex.chars().collect();
                    let mut out = format!(
                        "== {latex}   [w={:.3} h={:.3} d={:.3}]\n",
                        v["width"].as_f64().unwrap(), v["height"].as_f64().unwrap(), v["depth"].as_f64().unwrap()
                    );
                    outline(&v["root"], &chars, 0, &mut out);
                    println!("{out}");
                } else {
                    println!("{json}");
                }
            }
            Err(e) => {
                failed = !lenient;
                eprintln!("ERROR for {latex:?}: {e}");
            }
        }
    }
    if failed {
        std::process::exit(1);
    }
}
