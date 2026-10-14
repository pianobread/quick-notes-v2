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
