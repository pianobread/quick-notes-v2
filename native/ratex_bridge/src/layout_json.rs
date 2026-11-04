//! `ratex_layout_json`: the positioned box tree of an equation as JSON.
//!
//! Schema (version 1). All lengths are **em of the root font size**, y grows
//! downwards, the origin is the top-left corner of the equation *without*
//! padding -- i.e. the SVG pixel position of a point is
//! `em * px_per_em + padding`.
//!
//! ```text
//! {
//!   "version": 1,
//!   "latex": "<input, echoed>",
//!   "length": <number of Unicode scalar values in latex>,
//!   "display_mode": bool,
//!   "px_per_em": f64, "padding": f64,
//!   "width": f64, "height": f64, "depth": f64,   // em; same numbers as the SVG
//!   "baseline": f64,                              // == height
//!   "svg": {"width": px, "height": px},           // == viewBox size
//!   "root": Node
//! }
//! Node = {
//!   "kind":  "row" | "vbox" | "glyph" | "glyph-run" | "rule" | "kern" | "fraction"
//!          | "supsub" | "oplimits" | "radical" | "accent" | "leftright" | "array"
//!          | "cell" | "path" | "framed" | "raisebox" | "scaled" | "angl"
//!          | "overline" | "underline" | "prooftree" | "empty",
//!   "role":  "root" | "numerator" | "denominator" | "radicand" | "index" | "base"
//!          | "superscript" | "subscript" | "inner" | "left-delim" | "right-delim"
//!          | "accent" | "cell" | "body"          (absent for plain list items),
//!   "node":  parse-node type of the outermost source tag (e.g. "genfrac"),
//!   "tags":  [{"node": str, "src": [start, end]}, ...]   outermost first,
//!   "src":   [start, end] | null   // half-open range of *characters* in latex
//!   "content": [start, end] | null // src without surrounding {} / []
//!   "derived": true                // src was synthesised from the children
//!   "macro": {                     // outermost node of an expanded macro call
//!     "name": "\\boxed",            //   (\\boxed, \\ce, \\qty, a user \\newcommand ...)
//!     "call": [start, end],        //   name plus the arguments
//!     "args": [{"src": [s, e], "delim": "{" | "[" | "("}, ...]   // interiors, in order
//!   }
//!   // Every node that stands for a macro call as a whole (the "macro" node and
//!   // the wrapper boxes the expansion adds below it) has `content` = the
//!   // argument interior (first argument; first..last for several), so the
//!   // editor sees `\boxed{x}` as a wrapper around `x`, not around itself.
//!   "x": f64, "y": f64,            // top-left corner of the rect
//!   "w": f64, "h": f64, "d": f64,  // width, height above / depth below baseline
//!   "baseline": f64,               // absolute y of the baseline (y + h)
//!   "scale": f64,                  // cumulative size multiplier
//!   "char": "x",                   // glyph nodes
//!   "glyphs": [{"char": "a", "x": f64, "src": [s, e] | null}, ...],  // glyph-run nodes (absolute x)
//!   "row": int, "col": int,        // cell nodes
//!   "bar": {"y": f64, "thickness": f64},        // fraction nodes
//!   "children": [Node, ...]
//! }
//! ```

use ratex_layout::layout_box::{LayoutBox, SrcTag};
use ratex_layout::layout_tree::{build_layout_tree, TreeNode};
use ratex_layout::{layout, to_display_list_with_placements, LayoutOptions};
use ratex_parser::{parse_with_macro_calls, MacroCall};
use ratex_types::color::Color;
use ratex_types::math_style::MathStyle;
use serde_json::{json, Map, Value};
use std::cell::RefCell;
use std::collections::{HashMap, HashSet};

/// Parse, lay out and describe `latex`. Never used by the SVG / PDF paths.
pub fn layout_json(
    latex: &str,
    display_mode: bool,
    font_size: f64,
    padding: f64,
) -> Result<String, String> {
    let (nodes, byte_offset, calls) =
        parse_with_macro_calls(latex).map_err(|e| format!("RaTeX parse error: {e}"))?;
    let style = if display_mode {
        MathStyle::Display
    } else {
        MathStyle::Text
    };
    let options = LayoutOptions::default()
        .with_style(style)
        .with_color(Color::BLACK);
    let root_box: LayoutBox = layout(&nodes, &options);
    let placed = to_display_list_with_placements(&root_box);
    let tree = build_layout_tree(&root_box, &placed)
        .ok_or_else(|| "internal error: root box has no placement".to_string())?;

    let conv = Conv::new(latex, byte_offset, &calls);
    let mut root = conv.node(&tree);
    // The root row has no parse node of its own: it covers the parsed region.
    set_root_range(&mut root, &conv);

    let list = &placed.list;
    let doc = json!({
        "version": 1,
        "latex": latex,
        "length": conv.char_len(),
        "display_mode": display_mode,
        "px_per_em": font_size,
        "padding": padding,
        "width": list.width,
        "height": list.height,
        "depth": list.depth,
        "baseline": list.height,
        "svg": {
            "width": list.width * font_size + 2.0 * padding,
            "height": (list.height + list.depth) * font_size + 2.0 * padding,
        },
        "root": root,
    });
    serde_json::to_string(&doc).map_err(|e| format!("JSON error: {e}"))
}

struct Conv<'a> {
    text: &'a str,
    chars: Vec<char>,
    /// byte offset (into `text`) -> char index, for every char boundary.
    byte_to_char: Vec<usize>,
    base: usize,
    /// Macro calls by their (char) call range.
    calls: HashMap<Range, Vec<CallInfo>>,
    /// Call ranges whose outermost node already carries the `macro` field.
    claimed: RefCell<HashSet<Range>>,
}

type Range = [usize; 2];

#[derive(Clone)]
struct CallInfo {
    name: String,
    call: Range,
    args: Vec<(Range, char)>,
}

/// Macros whose argument may also be written in round brackets
/// (`\qty(x)`); everything else takes `{..}` / `[..]` groups only.
const PAREN_MACROS: &[&str] = &["\\qty", "\\mqty", "\\ev", "\\expval", "\\mel", "\\matrixel"];

impl<'a> Conv<'a> {
    fn new(text: &'a str, base: usize, calls: &[MacroCall]) -> Self {
        let chars: Vec<char> = text.chars().collect();
        let mut byte_to_char = vec![usize::MAX; text.len() + 1];
        for (ci, (bi, _)) in text.char_indices().enumerate() {
            byte_to_char[bi] = ci;
        }
        byte_to_char[text.len()] = chars.len();
        let mut conv = Conv {
            text,
            chars,
            byte_to_char,
            base,
            calls: HashMap::new(),
            claimed: RefCell::new(HashSet::new()),
        };
        conv.index_calls(calls);
        conv
    }

    /// Turn the parser's macro calls into char ranges and scan their arguments
    /// straight from the source text (the parser strips the braces).
    fn index_calls(&mut self, calls: &[MacroCall]) {
        for c in calls {
            let (s, name_end, e) = (self.ci(c.start), self.ci(c.name_end), self.ci(c.end));
            // Must really be this macro at this place in the text.
            let name_chars: Vec<char> = c.name.chars().collect();
            if s + name_chars.len() != name_end || self.chars.get(s..name_end) != Some(&name_chars[..]) {
                continue;
            }
            let parens = PAREN_MACROS.contains(&c.name.as_str());
            let mut args: Vec<(Range, char)> = Vec::new();
            let mut pos = name_end;
            while pos < e {
                while pos < e && self.chars[pos].is_whitespace() {
                    pos += 1;
                }
                if pos >= e {
                    break;
                }
                let (open, close) = match self.chars[pos] {
                    '{' => ('{', '}'),
                    '[' => ('[', ']'),
                    '(' if parens => ('(', ')'),
                    _ => break,
                };
                match self.matching(pos, open, close, e) {
                    Some(end) => {
                        args.push(([pos + 1, end], open));
                        pos = end + 1;
                    }
                    None => break,
                }
            }
            self.calls.entry([s, e]).or_default().push(CallInfo {
                name: c.name.clone(),
                call: [s, e],
                args,
            });
        }
    }

    /// Index of the delimiter that closes the one at `open_at` (braces nest,
    /// `\x` escapes), searching below `limit`.
    fn matching(&self, open_at: usize, open: char, close: char, limit: usize) -> Option<usize> {
        let mut depth = 0i32;
        let mut brace = 0i32;
        let mut i = open_at;
        while i < limit {
            let c = self.chars[i];
            if c == '\\' {
                i += 2;
                continue;
            }
            if open != '{' && c == '{' {
                brace += 1;
            } else if open != '{' && c == '}' {
                brace -= 1;
            } else if brace <= 0 {
                if c == open {
                    depth += 1;
                } else if c == close {
                    depth -= 1;
                    if depth == 0 {
                        return Some(i);
                    }
                }
            }
            i += 1;
        }
        None
    }

    fn char_len(&self) -> usize {
        self.chars.len()
    }

    /// Parser byte offset (relative to the stripped string) -> char index in
    /// the original text. Clamps and snaps to a char boundary.
    fn ci(&self, parser_byte: usize) -> usize {
        let mut b = (self.base + parser_byte).min(self.text.len());
        while b > 0 && self.byte_to_char[b] == usize::MAX {
            b -= 1;
        }
        self.byte_to_char[b]
    }

    fn range(&self, tag: &SrcTag) -> Range {
        let s = self.ci(tag.range.start);
        let e = self.ci(tag.range.end).max(s);
        [s, e]
    }

    /// `{...}` / `[...]` -> content range without the delimiters.
    fn content_of(&self, r: Range) -> Range {
        let [s, e] = r;
        if e >= s + 2 {
            let (a, b) = (self.chars[s], self.chars[e - 1]);
            if (a == '{' && b == '}') || (a == '[' && b == ']') {
                return [s + 1, e - 1];
            }
        }
        r
    }

    /// A parse node's own box often wraps one untagged structural box between
    /// kerns (genfrac: `[kern, Fraction, kern]`). Fold that box into the
    /// tagged parent so the editor sees one `fraction` node with the source
    /// range of the whole `\\frac{..}{..}` and the ink rectangle of the fraction.
    fn fold(&self, t: &TreeNode) -> Option<TreeNode> {
        if t.tags.is_empty() || t.kind != "row" {
            return None;
        }
        let mut real = t.children.iter().filter(|c| !matches!(c.kind, "kern" | "empty"));
        let only = real.next()?;
        if real.next().is_some() || !only.tags.is_empty() || only.kind == "glyph" || only.kind == "row" {
            return None;
        }
        let mut f = only.clone();
        f.role = t.role;
        f.tags = t.tags.clone();
        Some(f)
    }

    fn node(&self, t: &TreeNode) -> Value {
        if let Some(f) = self.fold(t) {
            return self.node(&f);
        }
        let mut m = Map::new();
        m.insert("kind".into(), json!(t.kind));
        if let Some(r) = t.role {
            m.insert("role".into(), json!(r));
        }
        let tags: Vec<Value> = t
            .tags
            .iter()
            .map(|g| json!({"node": g.node, "src": self.range(g)}))
            .collect();
        let mut src: Option<Range> = None;
        if let Some(first) = t.tags.first() {
            m.insert("node".into(), json!(first.node));
            src = Some(self.range(first));
        }
        m.insert("tags".into(), Value::Array(tags));

        // Macro call: the outermost node carries the call, and every node that
        // stands for the call as a whole points `content` at the argument.
        let mut content_override: Option<Range> = None;
        let mut multi_args: Vec<(Range, char)> = Vec::new();
        let mut chem_interior: Option<Range> = None;
        let mut claimed_here = false;
        if let Some(r) = src {
            if let Some(infos) = self.calls.get(&r) {
                let info = &infos[0];
                if let (Some(f), Some(l)) = (info.args.first(), info.args.last()) {
                    content_override = Some([f.0[0], l.0[1]]);
                    if info.args.len() > 1 {
                        multi_args = info.args.clone();
                    }
                }
                if self.claimed.borrow_mut().insert(r) {
                    claimed_here = true;
                    if CHEM_MACROS.contains(&info.name.as_str()) {
                        chem_interior = info.args.first().map(|a| a.0);
                    }
                    let args: Vec<Value> = info
                        .args
                        .iter()
                        .map(|(a, d)| json!({"src": a, "delim": d.to_string()}))
                        .collect();
                    m.insert(
                        "macro".into(),
                        json!({"name": info.name, "call": info.call, "args": args}),
                    );
                }
            }
        }

        let mut children: Vec<Value> = t.children.iter().map(|c| self.node(c)).collect();

        // A call with several arguments (`\\dv{f}{x}`): a box that holds the real
        // tokens of just one of them (the numerator, say) points at that argument.
        if !multi_args.is_empty() {
            let ranges: Vec<Range> = multi_args.iter().map(|a| a.0).collect();
            let mut hit: Vec<bool> = vec![false; ranges.len()];
            for c in &children {
                mark_args(c, &ranges, &mut hit);
            }
            // One argument: that one. Several (`\\dv[2]{f}{x}`: the order sits in
            // both boxes): the first braced one, so the editor never gets two
            // boxes that claim the same text.
            let pick = hit
                .iter()
                .enumerate()
                .filter(|(_, h)| **h)
                .map(|(i, _)| i)
                .find(|&i| multi_args[i].1 == '{')
                .or_else(|| hit.iter().position(|h| *h));
            if let Some(i) = pick {
                content_override = Some(ranges[i]);
            } else if !claimed_here {
                // Decoration the macro adds (the `^{n}` of a derivative, a bar):
                // no source of its own, so the editor does not offer a slot there.
                src = None;
                content_override = None;
            }
        }

        // Untagged containers (e.g. the Fraction box inside a genfrac's
        // null-delimiter row, or a bare layout row) borrow the span of their
        // children so the editor still sees a source range.
        let mut derived = false;
        if src.is_none() {
            let mut lo = usize::MAX;
            let mut hi = 0usize;
            for c in &children {
                if let Some(r) = c.get("src").and_then(range_of) {
                    lo = lo.min(r[0]);
                    hi = hi.max(r[1]);
                }
            }
            if lo != usize::MAX {
                src = Some([lo, hi]);
                derived = true;
            }
        }
        if src.is_none() && !t.glyphs.is_empty() {
            let mut lo = usize::MAX;
            let mut hi = 0usize;
            for (_, _, r) in &t.glyphs {
                if let Some(r) = r {
                    let s = self.ci(r.start);
                    lo = lo.min(s);
                    hi = hi.max(self.ci(r.end).max(s));
                }
            }
            if lo != usize::MAX {
                src = Some([lo, hi]);
                derived = true;
            }
        }
        match src {
            Some(r) => {
                m.insert("src".into(), json!(r));
                m.insert(
                    "content".into(),
                    json!(content_override.unwrap_or_else(|| self.content_of(r))),
                );
            }
            None => {
                m.insert("src".into(), Value::Null);
                m.insert("content".into(), Value::Null);
            }
        }
        if derived {
            m.insert("derived".into(), json!(true));
        }

        let top = t.baseline - t.height;
        m.insert("x".into(), json!(t.x));
        m.insert("y".into(), json!(top));
        m.insert("w".into(), json!(t.width));
        m.insert("h".into(), json!(t.height));
        m.insert("d".into(), json!(t.depth));
        m.insert("baseline".into(), json!(t.baseline));
        m.insert("scale".into(), json!(t.scale));
        if let Some(c) = t.ch {
            m.insert("char".into(), json!(c.to_string()));
        }
        if !t.glyphs.is_empty() {
            let gl: Vec<Value> = t
                .glyphs
                .iter()
                .map(|(c, x, r)| {
                    let src = r.map(|r| {
                        let s = self.ci(r.start);
                        [s, self.ci(r.end).max(s)]
                    });
                    json!({"char": c.to_string(), "x": x, "src": src})
                })
                .collect();
            m.insert("glyphs".into(), Value::Array(gl));
        }
        if let Some((r, c)) = t.cell {
            m.insert("row".into(), json!(r));
            m.insert("col".into(), json!(c));
        }
        if let Some((y, th)) = t.bar {
            m.insert("bar".into(), json!({"y": y, "thickness": th}));
        }
        m.insert("children".into(), Value::Array(std::mem::take(&mut children)));
        let mut out = Value::Object(m);
        if let (Some(interior), Some(call)) = (chem_interior, src) {
            self.align_chem(&mut out, interior, call);
        }
        out
    }

    /// Give the glyphs of a `\\ce` / `\\pu` call source ranges (see the schema
    /// notes): the nodes below the call stand for the call as a whole, so their
    /// ranges are replaced by the hull of what they contain.
    fn align_chem(&self, node: &mut Value, interior: Range, call: Range) {
        let mut al = ChemAlign {
            chars: &self.chars,
            cursor: interior[0],
            end: interior[1],
        };
        if let Value::Object(m) = node {
            m.insert("node".into(), json!("chem"));
            if let Some(Value::Array(children)) = m.get_mut("children") {
                for c in children.iter_mut() {
                    chem_visit(c, &mut al, call);
                }
            }
        }
    }
}

/// Macros whose output is not related to the argument's characters.
const CHEM_MACROS: &[&str] = &["\\ce", "\\pu"];

struct ChemAlign<'a> {
    chars: &'a [char],
    cursor: usize,
    end: usize,
}

impl ChemAlign<'_> {
    /// The next argument character that produced the output glyph `out`.
    /// Skips characters that never become glyphs (`^ _ { }`, spaces, arrow
    /// strokes) and at most two others (`e` of `1.2e3`, which becomes `⋅10`).
    fn next(&mut self, out: char) -> Option<Range> {
        let want = match out {
            '\u{2212}' | '\u{2013}' | '\u{2014}' => '-',
            c => c,
        };
        let mut j = self.cursor;
        let mut skipped = 0;
        while j < self.end {
            let c = self.chars[j];
            if c == want {
                self.cursor = j + 1;
                return Some([j, j + 1]);
            }
            if c == '\\' {
                // a control word (`\Delta` over an arrow) never lines up with a glyph
                j += 1;
                while j < self.end && self.chars[j].is_ascii_alphabetic() {
                    j += 1;
                }
                continue;
            }
            let noise = c.is_whitespace() || "^_{}$[]<>=~|-".contains(c);
            if !noise {
                skipped += 1;
                if skipped > 2 {
                    return None;
                }
            }
            j += 1;
        }
        None
    }
}

fn set_src(m: &mut Map<String, Value>, r: Option<Range>) {
    match r {
        Some(r) => {
            m.insert("src".into(), json!(r));
            m.insert("content".into(), json!(r));
            m.insert("derived".into(), json!(true));
        }
        None => {
            m.insert("src".into(), Value::Null);
            m.insert("content".into(), Value::Null);
            m.remove("derived");
        }
    }
}

fn hull(a: Option<Range>, b: Option<Range>) -> Option<Range> {
    match (a, b) {
        (Some(x), Some(y)) => Some([x[0].min(y[0]), x[1].max(y[1])]),
        (x, None) => x,
        (None, y) => y,
    }
}

/// Re-derive the ranges below a chemistry call; returns the node's new range.
fn chem_visit(v: &mut Value, al: &mut ChemAlign, call: Range) -> Option<Range> {
    let Value::Object(m) = v else { return None };
    let kind = m.get("kind").and_then(|k| k.as_str()).unwrap_or("").to_string();
    match kind.as_str() {
        "glyph" => {
            let ch = m.get("char").and_then(|c| c.as_str()).and_then(|s| s.chars().next());
            let r = ch.and_then(|c| al.next(c));
            set_src(m, r);
            r
        }
        "glyph-run" => {
            let mut all: Option<Range> = None;
            if let Some(Value::Array(gl)) = m.get_mut("glyphs") {
                for g in gl.iter_mut() {
                    let ch = g.get("char").and_then(|c| c.as_str()).and_then(|s| s.chars().next());
                    let r = ch.and_then(|c| al.next(c));
                    g["src"] = r.map_or(Value::Null, |r| json!(r));
                    all = hull(all, r);
                }
            }
            set_src(m, all);
            all
        }
        _ => {
            let mut all: Option<Range> = None;
            if let Some(Value::Array(children)) = m.get_mut("children") {
                for c in children.iter_mut() {
                    all = hull(all, chem_visit(c, al, call));
                }
            }
            let own = m.get("src").and_then(range_of);
            if own == Some(call) || own.is_none() {
                set_src(m, all);
                all
            } else {
                own
            }
        }
    }
}

/// Which argument interiors contain a source range of `v` or its descendants.
fn mark_args(v: &Value, args: &[Range], hit: &mut [bool]) {
    let mut check = |r: Range| {
        for (i, a) in args.iter().enumerate() {
            if r[0] >= a[0] && r[1] <= a[1] && r[1] > r[0] {
                hit[i] = true;
            }
        }
    };
    if let Some(r) = v.get("src").and_then(range_of) {
        check(r);
    }
    if let Some(gs) = v.get("glyphs").and_then(|g| g.as_array()) {
        for g in gs {
            if let Some(r) = g.get("src").and_then(range_of) {
                check(r);
            }
        }
    }
    if let Some(cs) = v.get("children").and_then(|c| c.as_array()) {
        for c in cs {
            mark_args(c, args, hit);
        }
    }
}

fn range_of(v: &Value) -> Option<Range> {
    let a = v.as_array()?;
    Some([a.first()?.as_u64()? as usize, a.get(1)?.as_u64()? as usize])
}

fn set_root_range(root: &mut Value, conv: &Conv) {
    let start = conv.ci(0);
    let end = conv.char_len();
    // `$x$` / `$$x$$`: the parsed region excludes the outer dollars.
    let mut end_trim = end;
    while end_trim > start && conv.chars[end_trim - 1].is_whitespace() {
        end_trim -= 1;
    }
    let mut e = end_trim;
    if start > 0 && e > start && conv.chars[e - 1] == '$' {
        e -= 1;
        while e > start && conv.chars[e - 1] == '$' && start >= 2 && conv.chars[start - 1] == '$' {
            e -= 1;
        }
        // strip the trailing whitespace the parser trimmed from the body
        while e > start && conv.chars[e - 1].is_whitespace() {
            e -= 1;
        }
    }
    if let Value::Object(m) = root {
        m.insert("role".into(), json!("root"));
        m.insert("src".into(), json!([start, e.max(start)]));
        m.insert("content".into(), json!([start, e.max(start)]));
        m.remove("derived");
    }
}
