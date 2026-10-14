use std::ffi::{CStr, CString};
use std::os::raw::{c_char, c_int};

use ratex_layout::{layout, to_display_list, LayoutOptions};
use ratex_parser::parse;

mod layout_json;
pub use layout_json::layout_json;
use ratex_svg::{render_to_svg, SvgOptions};
use ratex_pdf::{render_to_pdf, PdfOptions};
use ratex_types::color::Color;
use ratex_types::math_style::MathStyle;

fn set_error(message: &str) {
    ERROR.with(|e| {
        *e.borrow_mut() = Some(
            CString::new(message.replace('\0', ""))
                .unwrap_or_else(|_| CString::new("RaTeX error").unwrap())
        );
    });
}

thread_local! {
    static ERROR: std::cell::RefCell<Option<CString>> = const { std::cell::RefCell::new(None) };
}

fn clear_error() {
    ERROR.with(|e| *e.borrow_mut() = None);
}

fn last_error_ptr() -> *const c_char {
    ERROR.with(|e| {
        e.borrow()
            .as_ref()
            .map(|s| s.as_ptr())
            .unwrap_or(std::ptr::null())
    })
}

fn input_string(ptr: *const c_char) -> Result<String, String> {
    if ptr.is_null() {
        return Err("LaTeX pointer is null".into());
    }
    let s = unsafe { CStr::from_ptr(ptr) }
        .to_str()
        .map_err(|e| format!("LaTeX is not valid UTF-8: {e}"))?;
    Ok(s.to_owned())
}

fn make_display_list(latex: &str, display_mode: bool) -> Result<ratex_types::display_item::DisplayList, String> {
    let nodes = parse(latex).map_err(|e| format!("RaTeX parse error: {e}"))?;
    let style = if display_mode { MathStyle::Display } else { MathStyle::Text };
    let options = LayoutOptions::default()
        .with_style(style)
        .with_color(Color::BLACK);
    let layout_box = layout(&nodes, &options);
    Ok(to_display_list(&layout_box))
}

fn write_bytes(bytes: Vec<u8>, out_ptr: *mut *mut u8, out_len: *mut usize) -> c_int {
    if out_ptr.is_null() || out_len.is_null() {
        set_error("output pointer is null");
        return 1;
    }

    let boxed = bytes.into_boxed_slice();
    let len = boxed.len();
    let ptr = Box::into_raw(boxed) as *mut u8;

    unsafe {
        *out_ptr = ptr;
        *out_len = len;
    }
    0
}

/// Render LaTeX to a self-contained SVG.
///
/// The returned buffer must be released with `ratex_free_buffer`.
#[no_mangle]
pub unsafe extern "C" fn ratex_render_svg(
    latex: *const c_char,
    display_mode: c_int,
    font_size: f64,
    padding: f64,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) -> c_int {
    clear_error();

    let latex = match input_string(latex) {
        Ok(v) => v,
        Err(e) => {
            set_error(&e);
            return 1;
        }
    };

    let list = match make_display_list(&latex, display_mode != 0) {
        Ok(v) => v,
        Err(e) => {
            set_error(&e);
            return 1;
        }
    };

    let options = SvgOptions {
        font_size: if font_size > 0.0 { font_size } else { 40.0 },
        padding: if padding >= 0.0 { padding } else { 10.0 },
        stroke_width: 1.5,
        embed_glyphs: true,
        font_dir: String::new(),
    };

    let svg = render_to_svg(&list, &options);
    write_bytes(svg.into_bytes(), out_ptr, out_len)
}

/// Render LaTeX to a compact vector PDF containing the equation.
///
/// The returned buffer must be released with `ratex_free_buffer`.
#[no_mangle]
pub unsafe extern "C" fn ratex_render_pdf(
    latex: *const c_char,
    display_mode: c_int,
    font_size: f64,
    padding: f64,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) -> c_int {
    clear_error();

    let latex = match input_string(latex) {
        Ok(v) => v,
        Err(e) => {
            set_error(&e);
            return 1;
        }
    };

    let list = match make_display_list(&latex, display_mode != 0) {
        Ok(v) => v,
        Err(e) => {
            set_error(&e);
            return 1;
        }
    };

    let options = PdfOptions {
        font_size: if font_size > 0.0 { font_size } else { 40.0 },
        padding: if padding >= 0.0 { padding } else { 10.0 },
        stroke_width: 1.5,
        font_dir: String::new(),
    };

    let pdf = match render_to_pdf(&list, &options) {
        Ok(v) => v,
        Err(e) => {
            set_error(&format!("RaTeX PDF error: {e}"));
            return 1;
        }
    };

    write_bytes(pdf, out_ptr, out_len)
}

#[no_mangle]
pub extern "C" fn ratex_last_error() -> *const c_char {
    last_error_ptr()
}

#[no_mangle]
pub unsafe extern "C" fn ratex_free_buffer(ptr: *mut u8, len: usize) {
    if ptr.is_null() || len == 0 {
        return;
    }

    let slice = std::ptr::slice_from_raw_parts_mut(ptr, len);
    drop(Box::from_raw(slice));
}

/// Layout tree as JSON (see `layout_json.rs` for the schema).
///
/// Same arguments and ownership rules as `ratex_render_svg`: the returned
/// UTF-8 buffer must be released with `ratex_free_buffer`; on failure the
/// return value is 1 and `ratex_last_error` describes the problem.
#[no_mangle]
pub unsafe extern "C" fn ratex_layout_json(
    latex: *const c_char,
    display_mode: c_int,
    font_size: f64,
    padding: f64,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) -> c_int {
    clear_error();

    let latex = match input_string(latex) {
        Ok(v) => v,
        Err(e) => {
            set_error(&e);
            return 1;
        }
    };

    let font_size = if font_size > 0.0 { font_size } else { 40.0 };
    let padding = if padding >= 0.0 { padding } else { 10.0 };

    // A panic must never unwind across the C ABI.
    let result = std::panic::catch_unwind(|| layout_json(&latex, display_mode != 0, font_size, padding));
    match result {
        Ok(Ok(json)) => write_bytes(json.into_bytes(), out_ptr, out_len),
        Ok(Err(e)) => {
            set_error(&e);
            1
        }
        Err(_) => {
            set_error("RaTeX layout panicked");
            1
        }
    }
}
