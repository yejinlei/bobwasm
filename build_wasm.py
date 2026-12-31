#!/usr/bin/env python3
"""Compile Bndrwe/bob to WebAssembly (wasm32-unknown-unknown) for in-browser GLB generation."""
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BOB_ROOT = ROOT / "bob"
WORK = ROOT / "wasm_build"
DIST = ROOT / "dist"

sys.path.insert(0, str(BOB_ROOT / "tools" / "metal"))
from compat import translate  # noqa: E402

CARGO_TOML = """[package]
name = "bob_wasm"
version = "0.1.0"
edition = "2021"

[lib]
name = "bob_wasm"
path = "lib.rs"
crate-type = ["cdylib"]

[profile.release]
opt-level = 3
codegen-units = 1
lto = "fat"
panic = "abort"
strip = "symbols"

[workspace]
"""

WASM_CLI_RS = r"""//! Minimal cli stub + WASM FFI exports for in-browser Bob -> GLB generation.
use crate::at::At;
use crate::export;
use crate::kernel;
use crate::lang::*;
use crate::math::*;
use crate::mesh::*;
use crate::real::*;
use crate::text::*;

/// Applies `--set name=value` (or several, `a=1;b=2`).
#[inline(never)]
pub fn set_var(prog: &mut Vec<Stmt>, s: &str) -> Result<(), Fail> {
    let v = parse(s).map_err(|e| words!(w!("--set "), s, w!(": "), e))?;
    for st in &v {
        let Stmt::Assign(name, e, _) = st else {
            return Err(words!(w!("--set "), s, m!(": give name=value")));
        };
        let mut i = 0;
        while i < prog.len() && !matches!(prog.at(i), Stmt::Assign(n, _, _) if is(n, name)) {
            i += 1;
        }
        match prog.get_mut(i) {
            Some(Stmt::Assign(_, old, _)) => replace_by(old, e.clone()),
            _ => {
                return Err(words!(
                    w!("--set "),
                    name,
                    m!(": the script has no top-level `"),
                    name,
                    w!(" = ...`")
                ))
            }
        }
    }
    Ok(())
}

/// An `f32` from its bits, widened; a NaN reads as 0.
pub fn wide_f32(bits: u32) -> f64 {
    let x = f32::from_bits(bits);
    if x.is_nan() { 0.0 } else { x as f64 }
}

/// Joins the corners of `m` that are in one place, as those of a mesh that was read.
#[inline(never)]
pub fn close(m: &mut Mesh) {
    finish(m, rl(0.0), &mut String::new());
}

#[inline(never)]
fn finish(m: &mut Mesh, least: Real, why: &mut String) {
    let n = m.verts.len();
    if m.verts.iter().any(|v| !v.len2().is_finite()) {
        put!(*why, m!(": vertex coordinates must be finite numbers"));
    } else if m.faces.iter().any(|f| f.iter().any(|&i| i as usize >= n)) {
        put!(*why, m!(": a face refers to a missing vertex"));
    }
    if why.is_empty() {
        let (lo, hi) = m.bbox();
        weld(m, 1e-6 * fmax(least, hi.sub(lo).len()));
        if m.verts.len() < n {
            m.hold();
            m.drape(None);
        }
    }
}

// ============================================================================
// WASM FFI state & helpers (single-threaded wasm32-unknown-unknown)
// ============================================================================

static mut LAST_GLB: Vec<u8> = Vec::new();
static mut LAST_REPORT: Vec<u8> = Vec::new();

fn json_escape(s: &str, out: &mut String) {
    out.push('"');
    for ch in s.chars() {
        match ch {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if (c as u32) < 0x20 => {
                let hex = b"0123456789abcdef";
                let v = c as usize;
                out.push_str("\\u00");
                out.push(hex[(v >> 4) & 0xf] as char);
                out.push(hex[v & 0xf] as char);
            }
            c => out.push(c),
        }
    }
    out.push('"');
}

fn push_f64(x: f64, out: &mut String) {
    if x.is_finite() {
        use std::fmt::Write;
        let _ = write!(out, "{:.5}", x);
    } else {
        out.push_str("0");
    }
}

#[no_mangle]
pub extern "C" fn wasm_alloc(len: usize) -> *mut u8 {
    let mut buf = Vec::<u8>::with_capacity(len);
    let ptr = buf.as_mut_ptr();
    std::mem::forget(buf);
    ptr
}

#[no_mangle]
pub extern "C" fn wasm_free(ptr: *mut u8, len: usize) {
    if !ptr.is_null() && len > 0 {
        unsafe {
            let _ = Vec::from_raw_parts(ptr, 0, len);
        }
    }
}

#[no_mangle]
pub extern "C" fn bob_glb_ptr() -> *const u8 {
    unsafe { LAST_GLB.as_ptr() }
}

#[no_mangle]
pub extern "C" fn bob_glb_len() -> usize {
    unsafe { LAST_GLB.len() }
}

#[no_mangle]
pub extern "C" fn bob_report_ptr() -> *const u8 {
    unsafe { LAST_REPORT.as_ptr() }
}

#[no_mangle]
pub extern "C" fn bob_report_len() -> usize {
    unsafe { LAST_REPORT.len() }
}

/// Returns Bob's language specification text for `topic` (empty string for core spec).
#[no_mangle]
pub extern "C" fn bob_spec(topic_ptr: *const u8, topic_len: usize) -> usize {
    let topic = if topic_ptr.is_null() || topic_len == 0 {
        ""
    } else {
        let slice = unsafe { std::slice::from_raw_parts(topic_ptr, topic_len) };
        std::str::from_utf8(slice).unwrap_or("")
    };
    let text = spec_text(topic);
    unsafe {
        LAST_REPORT = text.into_bytes();
        LAST_REPORT.len()
    }
}

/// Evaluates a Bob `.pipe` script and exports all parts to a GLB buffer.
/// Returns 1 on success, 0 on error.
/// Retrieve GLB bytes via `bob_glb_ptr`/`bob_glb_len` and JSON report via `bob_report_ptr`/`bob_report_len`.
#[no_mangle]
pub extern "C" fn bob_eval_glb(src_ptr: *const u8, src_len: usize) -> u32 {
    unsafe {
        LAST_GLB.clear();
        LAST_REPORT.clear();
    }

    let src = if src_ptr.is_null() || src_len == 0 {
        ""
    } else {
        let slice = unsafe { std::slice::from_raw_parts(src_ptr, src_len) };
        match std::str::from_utf8(slice) {
            Ok(s) => s,
            Err(_) => {
                unsafe {
                    LAST_REPORT = br#"{"ok":false,"error":"Invalid UTF-8 in script"}"#.to_vec();
                }
                return 0;
            }
        }
    };

    let mut it = Interp::new();
    it.reset();
    renew(
        &mut it.scene.glb_instances,
        Some(GlbInstances {
            groups: 0,
            placements: Vec::new(),
        }),
    );
    it.time = [rl(0.0), rl(1.0), rl(30.0)];

    let sets: Vec<String> = Vec::new();
    let prog = match it.parsed(src, usize::MAX, &sets) {
        Ok(p) => p,
        Err(e) => {
            let mut rep = String::from(r#"{"ok":false,"error":"#);
            json_escape(&e, &mut rep);
            rep.push('}');
            unsafe { LAST_REPORT = rep.into_bytes(); }
            return 0;
        }
    };

    if let Err(e) = it.run(&prog) {
        let mut rep = String::from(r#"{"ok":false,"error":"#);
        json_escape(&e, &mut rep);
        rep.push('}');
        unsafe { LAST_REPORT = rep.into_bytes(); }
        return 0;
    }
    it.forget();

    let parts: Vec<(&str, &Mesh)> = it
        .scene
        .parts
        .iter()
        .map(|(name, m)| (name.as_str(), &***m))
        .collect();

    let takes: Vec<export::Take> = Vec::new();
    let mut spans: Vec<Clip> = Vec::new();
    let glb_bytes = export::glb(&parts, None, Some(&it.scene), &takes, &mut spans, 30);

    let warns = warnings(&it.scene, it.scene.warn.clone());

    let mut rep = String::from(r#"{"ok":true,"glbBytes":"#);
    {
        use std::fmt::Write;
        let _ = write!(rep, "{}", glb_bytes.len());
    }
    rep.push_str(r#","parts":["#);
    for (idx, (name, m)) in parts.iter().enumerate() {
        if idx > 0 {
            rep.push(',');
        }
        let (lo, hi) = m.bbox();
        let mut tris: Vec<[u32; 3]> = Vec::new();
        for f in &m.faces {
            if f.len() >= 3 {
                for k in 1..(f.len() - 1) {
                    tris.push([f[0], f[k], f[k + 1]]);
                }
            }
        }
        let wt = kernel::is_closed(&tris, m.verts.len() as u32);
        let vol = m.volume().0;
        rep.push_str(r#"{"name":"#);
        json_escape(name, &mut rep);
        rep.push_str(r#","faces":"#);
        {
            use std::fmt::Write;
            let _ = write!(rep, "{}", m.faces.len());
        }
        rep.push_str(r#","verts":"#);
        {
            use std::fmt::Write;
            let _ = write!(rep, "{}", m.verts.len());
        }
        rep.push_str(r#","watertight":"#);
        rep.push_str(if wt { "true" } else { "false" });
        rep.push_str(r#","volume":"#);
        push_f64(vol, &mut rep);
        rep.push_str(r#","bbox":[["#);
        push_f64(lo.x.0, &mut rep);
        rep.push(',');
        push_f64(lo.y.0, &mut rep);
        rep.push(',');
        push_f64(lo.z.0, &mut rep);
        rep.push_str("],[");
        push_f64(hi.x.0, &mut rep);
        rep.push(',');
        push_f64(hi.y.0, &mut rep);
        rep.push(',');
        push_f64(hi.z.0, &mut rep);
        rep.push_str("]]}");
    }
    rep.push_str(r#"],"warnings":["#);
    for (idx, w) in warns.iter().enumerate() {
        if idx > 0 {
            rep.push(',');
        }
        json_escape(w, &mut rep);
    }
    rep.push_str(r#"],"logs":["#);
    for (idx, l) in it.scene.log.iter().enumerate() {
        if idx > 0 {
            rep.push(',');
        }
        json_escape(l, &mut rep);
    }
    rep.push_str("]}");

    unsafe {
        LAST_GLB = glb_bytes;
        LAST_REPORT = rep.into_bytes();
    }
    1
}
"""


def edit(path: Path, *changes):
    s = path.read_text(encoding="utf-8")
    for old, new in changes:
        if s.count(old) != 1:
            raise ValueError(f"{path.name}: expected once, found {s.count(old)} times: {old!r}")
        s = s.replace(old, new)
    path.write_text(s, encoding="utf-8", newline="\n")


def patch_for_wasm(work: Path):
    # 1. Copy render/lanes.rs and tools/native/sse2.rs
    (work / "render").mkdir(exist_ok=True)
    shutil.copy(BOB_ROOT / "tools" / "metal" / "lanes.rs", work / "render" / "lanes.rs")
    shutil.copy(BOB_ROOT / "tools" / "native" / "sse2.rs", work / "sse2.rs")

    # 2. Replace main.rs with lib.rs (no fn main, add mod sse2)
    main_rs = (work / "main.rs").read_text(encoding="utf-8")
    main_rs = main_rs.replace("mod kernel;", "mod kernel;\nmod sse2;")
    main_rs = re.sub(r"fn main\(\)\s*\{[^}]*\}", "", main_rs)
    (work / "lib.rs").write_text(main_rs, encoding="utf-8", newline="\n")
    (work / "main.rs").unlink()

    # 3. Replace cli.rs with our WASM FFI + 3 pure helper functions
    (work / "cli.rs").write_text(WASM_CLI_RS, encoding="utf-8", newline="\n")

    # 4. Patch render.rs for wasm32 (single-threaded crew + 32-bit usize bit-shifts)
    render_rs = (work / "render.rs").read_text(encoding="utf-8")
    crew_idx = render_rs.index("pub fn crew(threads: usize, f: &(dyn Fn(usize) -> bool + Sync)) {")
    render_rs = render_rs[:crew_idx] + (
        "pub fn crew(_threads: usize, f: &(dyn Fn(usize) -> bool + Sync)) {\n"
        "    let mut next = 0usize;\n"
        "    while f(next) { next += 1; }\n"
        "}\n"
    )
    render_rs = render_rs.replace("const SUMS: usize = (1 << 40) - 1;", "const SUMS: usize = (1usize << 20) - 1;")
    render_rs = render_rs.replace("const STRAND: usize = 1 << 40;", "const STRAND: usize = 1usize << 28;")
    render_rs = render_rs.replace("const AIR: usize = 1 << 50;", "const AIR: usize = 1usize << 30;")
    render_rs = render_rs.replace("(at, v.x, by.x, 1 << 40)", "(at, v.x, by.x, 1usize << 20)")
    render_rs = render_rs.replace("(a.load(Ordering::Relaxed) >> 40) as u64", "(a.load(Ordering::Relaxed) >> 20) as u64")
    render_rs = render_rs.replace("let n = a >> 40;", "let n = a >> 20;")
    (work / "render.rs").write_text(render_rs, encoding="utf-8", newline="\n")

    # 4b. Patch conv.rs, uv.rs, mesh.rs, read.rs, draw.rs, jpeg.rs for 32-bit usize on wasm32
    edit(
        work / "conv.rs",
        (
            "wide_f64!(usize, u64);",
            "wide_f64!(u64);\nimpl ToF64 for usize {\n    #[inline(never)]\n    fn f64(self) -> f64 { self as f64 }\n    #[inline(always)]\n    fn f64_in(self) -> f64 { self as f64 }\n}",
        ),
        (
            "to_i64!(usize, u64);",
            "to_i64!(u64);\nimpl ToI64 for usize {\n    #[inline(always)]\n    fn i64(self) -> i64 { self as i64 }\n}",
        ),
    )
    edit(
        work / "uv.rs",
        ("at >> 48", "((at as u64) >> 48) as usize"),
        ("x >> 48", "((x as u64) >> 48) as usize"),
    )
    edit(
        work / "mesh.rs",
        ("if self.tones > i >> 48 {", "if self.tones > ((i as u64) >> 48) as usize {"),
    )
    edit(
        work / "read.rs",
        ("NO >> 32", "((NO as u64) >> 32) as usize"),
        ("to_usize().min(1 << 40)", "to_usize().min(1usize << 30)"),
        ("off.min(1 << 40), n.min(1 << 40)", "off.min(1usize << 30), n.min(1usize << 30)"),
    )
    edit(
        work / "draw.rs",
        ("f64::from((self % (1 << 32)) as u32)", "f64::from(self as u32)"),
    )
    jpeg_rs = (work / "jpeg.rs").read_text(encoding="utf-8")
    jpeg_rs = jpeg_rs.replace("1 << 62", "1usize << 30")
    jpeg_rs = jpeg_rs.replace("(1usize << 40, 1078384820155usize)", "(1usize << 20, 1078384usize)")
    jpeg_rs = jpeg_rs.replace("(x.wrapping_add(1 << 63) >> (n & 63)).wrapping_sub(1 << (63 - (n & 63)))", "(x.wrapping_add(1usize << 31) >> (n & 31)).wrapping_sub(1usize << (31 - (n & 31)))")
    jpeg_rs = jpeg_rs.replace("if x >> 63 > 0", "if x >> 31 > 0")
    (work / "jpeg.rs").write_text(jpeg_rs, encoding="utf-8", newline="\n")

    # 5. Patch elementary.rs & real.rs & render/lanes.rs using sse2.rs so mul_add/floor/ceil/round/trunc work cleanly on wasm32
    edit(
        work / "real.rs",
        *((f"self.0.{f}()", f"crate::sse2::{f}(self.0)") for f in ("floor", "ceil", "round", "trunc")),
    )
    edit(work / "render" / "lanes.rs", ("f64::floor", "crate::sse2::floor"))
    edit(
        work / "elementary.rs",
        ("a.mul_add(b, -p)", "crate::sse2::lost(a, b, p)"),
        ("(exponent * 0.5).floor()", "crate::sse2::floor(exponent * 0.5)"),
        ("(high * 1.4426950408889634).round_ties_even()", "crate::sse2::round_even(high * 1.4426950408889634)"),
        ("x.trunc()", "crate::sse2::trunc(x)"),
    )
    s = (work / "elementary.rs").read_text(encoding="utf-8").replace(".mul_add(", ".fused(")
    s = re.sub(r"^(mod \w+ \{)$", r"\1\n    use crate::sse2::Fused as _;", s, flags=re.M)
    (work / "elementary.rs").write_text(s, encoding="utf-8", newline="\n")

    # 6. Write Cargo.toml
    (work / "Cargo.toml").write_text(CARGO_TOML, encoding="utf-8", newline="\n")


def main():
    WORK.mkdir(parents=True, exist_ok=True)
    DIST.mkdir(parents=True, exist_ok=True)

    print("[1/3] Translating Bob Rattle sources to Rust...")
    translate(WORK)

    print("[2/3] Patching Rust sources for wasm32-unknown-unknown...")
    patch_for_wasm(WORK)

    print("[3/3] Compiling bob_wasm.wasm with cargo...")
    env = dict(os.environ)
    env["RUSTFLAGS"] = "-Awarnings"
    subprocess.run(
        ["cargo", "build", "--release", "--target", "wasm32-unknown-unknown"],
        cwd=WORK,
        check=True,
        env=env,
    )

    wasm_src = WORK / "target" / "wasm32-unknown-unknown" / "release" / "bob_wasm.wasm"
    wasm_dst = DIST / "bob.wasm"
    shutil.copy(wasm_src, wasm_dst)
    size_kb = wasm_dst.stat().st_size / 1024
    print(f"Done! Built {wasm_dst} ({size_kb:.1f} KB)")


if __name__ == "__main__":
    main()
