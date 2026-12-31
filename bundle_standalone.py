#!/usr/bin/env python3
"""Bundle dist/bob.wasm (gzip + base64) into zero-server standalone JS and single-file HTML."""
import base64
import gzip
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DIST = ROOT / "dist"
WASM_PATH = DIST / "bob.wasm"
HTML_PATH = DIST / "index.html"


def main():
    wasm_bytes = WASM_PATH.read_bytes()
    gz_bytes = gzip.compress(wasm_bytes, compresslevel=9)
    b64 = base64.b64encode(gz_bytes).decode("ascii")

    print(f"Raw WASM: {len(wasm_bytes)/1024:.1f} KB -> Gzip: {len(gz_bytes)/1024:.1f} KB -> Base64: {len(b64)/1024:.1f} KB")

    standalone_js = f"""/**
 * BobWasm Standalone (Zero-Server Edition)
 * Embeds gzip-compressed bob.wasm as base64. Works on file://, blob:, or any HTML without an HTTP server.
 *
 * Usage in any HTML (even opened via file://):
 *   <script src="./bob-wasm-standalone.js"></script>
 *   <script>
 *     (async () => {{
 *       await window.BobWasm.init();
 *       const {{ ok, glb, parts, warnings, error }} = window.BobWasm.evalToGlb('b = box(1)');
 *     }})();
 *   </script>
 */
(function (global) {{
  const BOB_WASM_GZ_B64 = "{b64}";
  const encoder = new TextEncoder();
  const decoder = new TextDecoder('utf-8');

  async function decodeEmbeddedWasm() {{
    const bin = atob(BOB_WASM_GZ_B64);
    const gz = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) gz[i] = bin.charCodeAt(i);
    if (typeof DecompressionStream === 'function') {{
      const ds = new DecompressionStream('gzip');
      const stream = new Blob([gz]).stream().pipeThrough(ds);
      return await new Response(stream).arrayBuffer();
    }}
    throw new Error('This browser does not support DecompressionStream("gzip").');
  }}

  class BobWasmClient {{
    constructor() {{
      this.instance = null;
      this.exports = null;
      this.ready = false;
      this._initPromise = null;
    }}

    async init() {{
      if (this.ready) return this;
      if (!this._initPromise) {{
        this._initPromise = (async () => {{
          const wasmBytes = await decodeEmbeddedWasm();
          const result = await WebAssembly.instantiate(wasmBytes, {{}});
          this.instance = result.instance;
          this.exports = this.instance.exports;
          this.ready = true;
          return this;
        }})();
      }}
      return this._initPromise;
    }}

    _ensureReady() {{
      if (!this.ready || !this.exports) {{
        throw new Error('BobWasm not initialized. Call `await BobWasm.init()` first.');
      }}
    }}

    evalToGlb(script) {{
      this._ensureReady();
      const t0 = performance.now();
      const bytes = encoder.encode(script);
      const ptr = this.exports.wasm_alloc(bytes.length || 1);
      try {{
        if (bytes.length > 0) {{
          new Uint8Array(this.exports.memory.buffer, ptr, bytes.length).set(bytes);
        }}
        const status = this.exports.bob_eval_glb(ptr, bytes.length);
        const repPtr = this.exports.bob_report_ptr();
        const repLen = this.exports.bob_report_len();
        const repText = decoder.decode(new Uint8Array(this.exports.memory.buffer, repPtr, repLen));
        const report = repText ? JSON.parse(repText) : {{ ok: false, error: 'Empty report' }};

        let glb = null;
        if (status === 1) {{
          const glbPtr = this.exports.bob_glb_ptr();
          const glbLen = this.exports.bob_glb_len();
          glb = new Uint8Array(this.exports.memory.buffer, glbPtr, glbLen).slice();
        }}

        return {{
          ok: status === 1 && report.ok !== false,
          glb,
          report,
          parts: report.parts || [],
          warnings: report.warnings || [],
          logs: report.logs || [],
          error: report.error || null,
          elapsedMs: +(performance.now() - t0).toFixed(2),
        }};
      }} finally {{
        this.exports.wasm_free(ptr, bytes.length || 1);
      }}
    }}

    spec(topic = '') {{
      this._ensureReady();
      const bytes = encoder.encode(topic);
      const ptr = this.exports.wasm_alloc(bytes.length || 1);
      try {{
        if (bytes.length > 0) {{
          new Uint8Array(this.exports.memory.buffer, ptr, bytes.length).set(bytes);
        }}
        const len = this.exports.bob_spec(ptr, bytes.length);
        const repPtr = this.exports.bob_report_ptr();
        return decoder.decode(new Uint8Array(this.exports.memory.buffer, repPtr, len));
      }} finally {{
        this.exports.wasm_free(ptr, bytes.length || 1);
      }}
    }}
  }}

  global.BobWasm = new BobWasmClient();
}})(typeof window !== 'undefined' ? window : globalThis);
"""

    js_out = DIST / "bob-wasm-standalone.js"
    js_out.write_text(standalone_js, encoding="utf-8", newline="\n")
    print(f"Wrote {js_out} ({js_out.stat().st_size/1024:.1f} KB)")

    # Build single-file standalone HTML (works directly on file:// with double-click!)
    html = HTML_PATH.read_text(encoding="utf-8")
    # Inject standalone_js as a classic <script> before the module script, and remove the ./bob-wasm.js import
    html = html.replace(
        "import { BobWasm } from './bob-wasm.js';",
        "const BobWasm = window.BobWasm;",
    )
    html = html.replace(
        "await BobWasm.init('./bob.wasm');",
        "await BobWasm.init();",
    )
    html = html.replace(
        '<script type="module">',
        f'<script>\n{standalone_js}\n</script>\n  <script type="module">',
        1,
    )
    html_out = DIST / "bob-studio-standalone.html"
    html_out.write_text(html, encoding="utf-8", newline="\n")
    print(f"Wrote {html_out} ({html_out.stat().st_size/1024:.1f} KB)")


if __name__ == "__main__":
    main()
