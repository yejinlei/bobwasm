/**
 * BobWasm — Browser/Agent JavaScript wrapper for Bndrwe/bob compiled to WebAssembly.
 *
 * Usage:
 *   import { BobWasm } from './bob-wasm.js';
 *   await BobWasm.init('./bob.wasm');
 *   const { ok, glb, parts, warnings, error } = BobWasm.evalToGlb(`
 *     mug = cyl(0.4, 1.0, segs=48) | mat("ceramic", color="#f5f5f5", roughness=0.2)
 *   `);
 */
const encoder = new TextEncoder();
const decoder = new TextDecoder('utf-8');

class BobWasmClient {
  constructor() {
    this.instance = null;
    this.exports = null;
    this.ready = false;
  }

  /**
   * Load and instantiate bob.wasm.
   * @param {string | URL | ArrayBuffer | Uint8Array} wasmSource
   */
  async init(wasmSource = './bob.wasm') {
    if (this.ready) return this;
    const imports = {};
    let result;
    if (wasmSource instanceof ArrayBuffer || ArrayBuffer.isView(wasmSource)) {
      result = await WebAssembly.instantiate(wasmSource, imports);
    } else if (typeof WebAssembly.instantiateStreaming === 'function') {
      try {
        result = await WebAssembly.instantiateStreaming(fetch(wasmSource), imports);
      } catch {
        const resp = await fetch(wasmSource);
        const bytes = await resp.arrayBuffer();
        result = await WebAssembly.instantiate(bytes, imports);
      }
    } else {
      const resp = await fetch(wasmSource);
      const bytes = await resp.arrayBuffer();
      result = await WebAssembly.instantiate(bytes, imports);
    }

    this.instance = result.instance;
    this.exports = this.instance.exports;
    this.ready = true;
    return this;
  }

  _ensureReady() {
    if (!this.ready || !this.exports) {
      throw new Error('BobWasm not initialized. Call `await BobWasm.init()` first.');
    }
  }

  /**
   * Evaluate a Bob `.pipe` script and return the generated GLB bytes + structured report.
   * @param {string} script
   * @returns {{ ok: boolean, glb: Uint8Array | null, report: object, parts: Array, warnings: string[], logs: string[], error: string | null, elapsedMs: number }}
   */
  evalToGlb(script) {
    this._ensureReady();
    const t0 = performance.now();
    const bytes = encoder.encode(script);
    const ptr = this.exports.wasm_alloc(bytes.length || 1);
    try {
      if (bytes.length > 0) {
        new Uint8Array(this.exports.memory.buffer, ptr, bytes.length).set(bytes);
      }
      const status = this.exports.bob_eval_glb(ptr, bytes.length);

      const repPtr = this.exports.bob_report_ptr();
      const repLen = this.exports.bob_report_len();
      const repText = decoder.decode(new Uint8Array(this.exports.memory.buffer, repPtr, repLen));
      const report = repText ? JSON.parse(repText) : { ok: false, error: 'Empty report' };

      let glb = null;
      if (status === 1) {
        const glbPtr = this.exports.bob_glb_ptr();
        const glbLen = this.exports.bob_glb_len();
        // Copy out of WASM linear memory so it stays valid across future calls
        glb = new Uint8Array(this.exports.memory.buffer, glbPtr, glbLen).slice();
      }

      return {
        ok: status === 1 && report.ok !== false,
        glb,
        report,
        parts: report.parts || [],
        warnings: report.warnings || [],
        logs: report.logs || [],
        error: report.error || null,
        elapsedMs: +(performance.now() - t0).toFixed(2),
      };
    } finally {
      this.exports.wasm_free(ptr, bytes.length || 1);
    }
  }

  /**
   * Query Bob's built-in language specification (equivalent to `bob spec [topic]`).
   * @param {string} topic
   * @returns {string}
   */
  spec(topic = '') {
    this._ensureReady();
    const bytes = encoder.encode(topic);
    const ptr = this.exports.wasm_alloc(bytes.length || 1);
    try {
      if (bytes.length > 0) {
        new Uint8Array(this.exports.memory.buffer, ptr, bytes.length).set(bytes);
      }
      const len = this.exports.bob_spec(ptr, bytes.length);
      const repPtr = this.exports.bob_report_ptr();
      return decoder.decode(new Uint8Array(this.exports.memory.buffer, repPtr, len));
    } finally {
      this.exports.wasm_free(ptr, bytes.length || 1);
    }
  }
}

export const BobWasm = new BobWasmClient();
if (typeof window !== 'undefined') {
  window.BobWasm = BobWasm;
}
