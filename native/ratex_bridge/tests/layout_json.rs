use quick_notes_ratex_bridge::layout_json;
use serde_json::Value;

fn doc(latex: &str) -> Value {
    serde_json::from_str(&layout_json(latex, true, 100.0, 2.0).unwrap()).unwrap()
}

fn find<'a>(n: &'a Value, pred: &dyn Fn(&Value) -> bool) -> Option<&'a Value> {
    if pred(n) {
        return Some(n);
    }
    n["children"].as_array()?.iter().find_map(|c| find(c, pred))
}

fn src(n: &Value) -> (u64, u64) {
    let a = n["src"].as_array().unwrap();
    (a[0].as_u64().unwrap(), a[1].as_u64().unwrap())
}

#[test]
fn fraction_slots_and_ranges() {
    let d = doc(r"\frac{a}{b}");
    let f = find(&d["root"], &|n| n["kind"] == "fraction").unwrap();
    assert_eq!(src(f), (0, 11));
    let num = find(f, &|n| n["role"] == "numerator").unwrap();
    let den = find(f, &|n| n["role"] == "denominator").unwrap();
    assert_eq!(src(num), (5, 8));
    assert_eq!(num["content"], serde_json::json!([6, 7]));
    assert_eq!(src(den), (8, 11));
    assert!(num["baseline"].as_f64().unwrap() < den["y"].as_f64().unwrap());
}

#[test]
fn scripts_and_radical() {
    let d = doc(r"x^2_i");
    let s = find(&d["root"], &|n| n["kind"] == "supsub").unwrap();
    assert!(find(s, &|n| n["role"] == "superscript").is_some());
    assert!(find(s, &|n| n["role"] == "subscript").is_some());
    let d = doc(r"\sqrt[3]{x+1}");
    let r = find(&d["root"], &|n| n["kind"] == "radical").unwrap();
    assert_eq!(src(find(r, &|n| n["role"] == "index").unwrap()), (5, 8));
    assert_eq!(src(find(r, &|n| n["role"] == "radicand").unwrap()), (8, 13));
}

#[test]
fn matrix_cells_and_empty_leftright() {
    let d = doc(r"\begin{pmatrix} a & b \\ c & d \end{pmatrix}");
    let cells = find(&d["root"], &|n| n["kind"] == "array").unwrap()["children"]
        .as_array().unwrap().len();
    assert_eq!(cells, 4);
    let d = doc(r"\left( \right)");
    let lr = find(&d["root"], &|n| n["kind"] == "leftright").unwrap();
    assert!(find(lr, &|n| n["role"] == "inner").is_some());
}

#[test]
fn offsets_are_characters_and_respect_stripping() {
    // leading whitespace and outer $ are stripped by the parser; ranges must
    // still index into the *original* string, in characters (é is 2 bytes).
    let d = doc(" $é+x^2$ ");
    let sup = find(&d["root"], &|n| n["role"] == "superscript").unwrap();
    let chars: Vec<char> = " $é+x^2$ ".chars().collect();
    let (s, e) = src(sup);
    assert_eq!(chars[s as usize..e as usize].iter().collect::<String>(), "2");
}

#[test]
fn errors_do_not_panic() {
    assert!(layout_json(r"\frac{a}", true, 100.0, 2.0).is_err());
    assert!(layout_json(r"\badcommand", true, 100.0, 2.0).is_err());
}

fn chars_of(latex: &str, r: (u64, u64)) -> String {
    latex.chars().skip(r.0 as usize).take((r.1 - r.0) as usize).collect()
}

fn content(n: &Value) -> (u64, u64) {
    let a = n["content"].as_array().unwrap();
    (a[0].as_u64().unwrap(), a[1].as_u64().unwrap())
}

#[test]
fn boxed_exposes_its_argument() {
    let l = r"\boxed{x^2+y}";
    let d = doc(l);
    let f = find(&d["root"], &|n| n["kind"] == "framed").unwrap();
    assert_eq!(f["macro"]["name"], r"\boxed");
    assert_eq!(chars_of(l, content(f)), "x^2+y");
    let body = find(f, &|n| n["role"] == "body").unwrap();
    assert_eq!(chars_of(l, content(body)), "x^2+y");
    // nodes inside the argument keep tight ranges (not stretched to the call end)
    let sup = find(f, &|n| n["kind"] == "supsub").unwrap();
    assert_eq!(chars_of(l, src(sup)), "x^2");
}

#[test]
fn nested_macro_arguments_keep_their_own_ranges() {
    let l = r"\boxed{\ket{x}+a}";
    let d = doc(l);
    let k = find(&d["root"], &|n| n["macro"]["name"] == r"\ket").unwrap();
    assert_eq!(chars_of(l, src(k)), r"\ket{x}");
    assert_eq!(chars_of(l, content(k)), "x");
}

#[test]
fn left_right_and_matrices_inside_macros_have_sane_ranges() {
    let l = r"\abs{x}";
    let d = doc(l);
    let lr = find(&d["root"], &|n| n["kind"] == "leftright").unwrap();
    assert_eq!(chars_of(l, content(lr)), "x");
    let l = r"\pmqty{a & b \\ c & d}";
    let d = doc(l);
    let cells: Vec<String> = find(&d["root"], &|n| n["kind"] == "array").unwrap()["children"]
        .as_array().unwrap().iter().map(|c| chars_of(l, src(c)).trim().to_string()).collect();
    assert_eq!(cells, ["a", "b", r"c", "d"]);
}

#[test]
fn physics_macros_parse() {
    for l in [
        r"\qty(x+y)", r"\qty[x]", r"\qty{x}", r"\qty|x|", r"\abs{x}", r"\norm{x}", r"\comm{A}{B}",
        r"\ev{A}{\psi}", r"\ev{A}", r"\mel{a}{A}{b}", r"\ketbra{a}{b}", r"\braket{a}{b}",
        r"\braket{a|b}", r"\braket{a}", r"\dd[3]{x}", r"\dd x", r"\dv{f}{x}", r"\dv[2]{f}{x}",
        r"\dv{x}", r"\pdv{f}{x}{y}", r"\pdv[2]{f}{x}", r"\grad(f)", r"\curl \vb{B}",
        r"\mqty(a & b \\ c & d)", r"\mqty[1 & 0 \\ 0 & 1]", r"\mqty(\imat{3})", r"\order{x^2}",
        r"\eval{f(x)}_0^1", r"\vb{v} \cdot \va{a}", r"\Tr \rho",
    ] {
        layout_json(l, true, 100.0, 2.0).unwrap_or_else(|e| panic!("{l}: {e}"));
    }
    // existing macros are not overridden
    assert!(layout_json(r"a \div b", true, 100.0, 2.0).is_ok());
}

#[test]
fn physics_brakets_choose_the_right_form() {
    // \braket{a}{b} -> <a|b> has a \middle, KaTeX \braket{a|b} does not.
    let d = doc(r"\braket{a}{b}");
    assert!(find(&d["root"], &|n| n["kind"] == "leftright").is_some());
    let d = doc(r"\braket{a|b}");
    assert!(find(&d["root"], &|n| n["kind"] == "leftright").is_none());
}

#[test]
fn chemistry_glyphs_know_their_source_characters() {
    let l = r"\ce{SO4^2-}";
    let d = doc(l);
    let c = find(&d["root"], &|n| n["node"] == "chem").unwrap();
    assert_eq!(c["macro"]["name"], r"\ce");
    assert_eq!(chars_of(l, content(c)), "SO4^2-");
    let mut got = Vec::new();
    fn walk(n: &Value, l: &str, got: &mut Vec<String>) {
        if n["kind"] == "glyph" && !n["src"].is_null() {
            got.push(chars_of(l, src(n)));
        }
        if let Some(gs) = n["glyphs"].as_array() {
            for g in gs {
                if !g["src"].is_null() {
                    let a = g["src"].as_array().unwrap();
                    got.push(chars_of(l, (a[0].as_u64().unwrap(), a[1].as_u64().unwrap())));
                }
            }
        }
        for c in n["children"].as_array().unwrap() {
            walk(c, l, got);
        }
    }
    walk(c, l, &mut got);
    assert_eq!(got, ["S", "O", "4", "2", "-"]);

    let l = r"\ce{H2O}";
    let d = doc(l);
    let sub = find(&d["root"], &|n| n["role"] == "subscript").unwrap();
    assert_eq!(chars_of(l, src(sub)), "2");
}
