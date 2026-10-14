// Regression helper: renders every line of a corpus file to SVG via the same
// pipeline as the bridge (parse -> layout -> display list -> svg).
// Usage: svg_dump <corpus.txt> <outdir>
use ratex_layout::{layout, to_display_list, LayoutOptions};
use ratex_parser::parse;
use ratex_svg::{render_to_svg, SvgOptions};
use ratex_types::color::Color;
use ratex_types::math_style::MathStyle;
use std::io::Write;

fn main() {
    let args: Vec<String> = std::env::args().collect();
    let corpus = std::fs::read_to_string(&args[1]).unwrap();
    let out = std::path::Path::new(&args[2]);
    std::fs::create_dir_all(out).unwrap();
    let mut summary = std::fs::File::create(out.join("summary.txt")).unwrap();
    for (i, line) in corpus.lines().enumerate() {
        if line.trim().is_empty() { continue; }
        for display in [true, false] {
            let res = std::panic::catch_unwind(|| {
                let nodes = parse(line).map_err(|e| format!("ERR {e}"))?;
                let style = if display { MathStyle::Display } else { MathStyle::Text };
                let opts = LayoutOptions::default().with_style(style).with_color(Color::BLACK);
                let lb = layout(&nodes, &opts);
                let dl = to_display_list(&lb);
                let svg = render_to_svg(&dl, &SvgOptions { font_size: 40.0, padding: 10.0, stroke_width: 1.5, embed_glyphs: true, font_dir: String::new() });
                Ok::<String, String>(svg)
            });
            let text = match res { Ok(Ok(s)) => s, Ok(Err(e)) => e, Err(_) => "PANIC".to_string() };
            let tag = if display { "d" } else { "t" };
            std::fs::write(out.join(format!("{i:04}{tag}.svg")), &text).unwrap();
            writeln!(summary, "{i:04}{tag}\t{}\t{}", if text.starts_with("ERR") || text == "PANIC" { text.chars().take(60).collect::<String>() } else { "ok".into() }, line).unwrap();
        }
    }
}
