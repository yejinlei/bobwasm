# BobWasm 接口文档

本文档介绍如何在浏览器（有/无服务器）、Node.js 以及 AI Agent 中调用 `bobwasm` 生成 GLB 并通过 Three.js 渲染。

---

## 1. 引入方式

### 方式 A：零服务器模式（推荐，`file://` / 单文件 HTML / TurboWarp 扩展）

引入 `dist/bob-wasm-standalone.js`（已内联 gzip 压缩后的 `bob.wasm`，无需网络请求）：

```html
<script src="./bob-wasm-standalone.js"></script>
<script>
  // 自动挂载到 window.BobWasm（Node.js 下为 globalThis.BobWasm）
  await window.BobWasm.init();
</script>
```

### 方式 B：标准 ES Module 模式（HTTP 服务）

```html
<script type="module">
  import { BobWasm } from './bob-wasm.js';
  await BobWasm.init('./bob.wasm');
</script>
```

### 方式 C：Node.js 环境

```js
// 零服务器版
require('./dist/bob-wasm-standalone.js');
await globalThis.BobWasm.init();

// 或 ES Module + 本地 wasm 文件
import fs from 'node:fs';
import { BobWasm } from './dist/bob-wasm.js';
await BobWasm.init(fs.readFileSync('./dist/bob.wasm'));
```

---

## 2. JavaScript API

### `await BobWasm.init(wasmSource?)`

初始化并实例化 WebAssembly 模块（幂等，重复调用直接返回）。

- **参数**：
  - `bob-wasm-standalone.js`：无需参数，自动解压内联的 WASM。
  - `bob-wasm.js`：`wasmSource` 可为 URL 字符串（默认 `'./bob.wasm'`）、`ArrayBuffer` 或 `Uint8Array`。
- **返回**：`Promise<BobWasmClient>`

---

### `BobWasm.evalToGlb(script)`

执行 Bob `.pipe` 建模脚本，返回二进制 GLB 与结构化自检报告。

- **参数**：
  - `script: string` — Bob 建模脚本（注意：注释使用 `#`，不支持 `//`）。
- **返回值**：

```ts
interface EvalResult {
  ok: boolean;               // 是否成功生成 GLB
  glb: Uint8Array | null;    // 标准 glTF 2.0 二进制 GLB（可直接交给 Three.js 或保存为 .glb）
  elapsedMs: number;         // 本次建模 + 导出耗时（毫秒）
  error: string | null;      // 失败时的精确报错（含行号、列号与修正提示）
  warnings: string[];        // 建模警告（如零件几乎接触但未合并）
  logs: string[];            // 脚本日志输出
  parts: Array<{
    name: string;            // 零件名称
    faces: number;           // 面数
    verts: number;           // 顶点数
    watertight: boolean;     // 是否闭合水密实体
    volume: number;          // 体积
    bbox: [                  // 包围盒 [min, max]
      [number, number, number],
      [number, number, number]
    ];
  }>;
  report: object;            // 原始 JSON 报告对象
}
```

#### 示例

```js
const res = window.BobWasm.evalToGlb(`
# 陶瓷咖啡杯
outer = cyl(0.42, 0.95, segs=48) | move(0, 0, 0.475)
inner = cyl(0.36, 0.90, segs=48) | move(0, 0, 0.52)
handle = torus(0.24, 0.045, segs=36) | rot(90, 0, 0) | move(0.40, 0, 0.48)
mug = outer | cut(inner) | add(handle) | mat("ceramic", color="#f2efe9", roughness=0.18)
`);

if (res.ok) {
  console.log('GLB 字节数:', res.glb.byteLength, '零件:', res.parts);
} else {
  console.error('脚本错误:', res.error);
}
```

---

### `BobWasm.spec(topic?)`

查询 Bob 内置语言规范（等价于命令行 `bob spec [topic]`），方便 AI Agent 按需查阅语法。

- **参数**：`topic: string`（默认 `''` 返回核心语法；可传 `'gear'`、`'mat'`、`'bevel'` 等主题名）
- **返回**：`string`

```js
const coreSpec = window.BobWasm.spec('');
const gearSpec = window.BobWasm.spec('gear');
```

---

## 3. Three.js 渲染接入

### 使用 `GLTFLoader.parse()`（推荐）

```js
import * as THREE from 'three';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';

await window.BobWasm.init();
const { ok, glb, error } = window.BobWasm.evalToGlb(script);
if (!ok) throw new Error(error);

const loader = new GLTFLoader();
loader.parse(glb.buffer, '', (gltf) => {
  scene.add(gltf.scene);
});
```

### 在 `dist/index.html` / `dist/bob-studio-standalone.html` 中直接调用

页面已暴露全局函数 `window.renderBobScript(script)`，Agent 可直接调用完成“建模 → GLB → Three.js 渲染 + 自动居中相机”：

```js
const res = await window.renderBobScript(`
  g = gear(teeth=24, module=0.12, h=0.35)
    | cut(cyl(0.35, 0.5, segs=48))
    | mat("brass", color="#d4a64a", metallic=0.92, roughness=0.25)
`);
```

---

## 4. AI Agent 集成建议（含超时与兜底降级）

1. **自动纠错闭环**：若 `res.ok === false`，直接将 `res.error` 反馈给大模型修正脚本后重试。
2. **超时与降级**：对 `BobWasm.init()` 加超时保护（如 `4000ms`），若初始化超时或 `evalToGlb` 失败，可平滑降级回基础几何体渲染。
3. **语法提醒**：在 System Prompt 中提示模型：
   - Bob 注释用 `#`（不要用 `//`）
   - 常用基元：`box(w, d, h)`、`cyl(r, h, segs=48)`、`cone(r1, r2, h)`、`sphere(r)`、`torus(R, r)`、`gear(teeth=24, module=0.12, h=0.35)`
   - 常用管道：`move(x,y,z)`、`rot(rx,ry,rz)`、`bevel(vertical, r, segs=6)`、`cut(other)`、`add(other)`、`mat("name", color="#hex", metallic=0..1, roughness=0..1)`

---

## 5. 底层 WASM FFI 导出（高级用法）

如需自行封装 `dist/bob.wasm`，其导出的 C ABI 函数如下：

| 导出函数 | 签名 | 说明 |
|---|---|---|
| `memory` | `WebAssembly.Memory` | WASM 线性内存 |
| `wasm_alloc` | `(len: usize) -> *mut u8` | 分配输入缓冲区 |
| `wasm_free` | `(ptr: *mut u8, len: usize) -> void` | 释放输入缓冲区 |
| `bob_eval_glb` | `(src_ptr: *const u8, src_len: usize) -> u32` | 执行脚本并导出 GLB（`1` 成功，`0` 失败） |
| `bob_glb_ptr` / `bob_glb_len` | `() -> *const u8` / `() -> usize` | 获取最近一次生成的 GLB 内存指针与长度 |
| `bob_report_ptr` / `bob_report_len` | `() -> *const u8` / `() -> usize` | 获取最近一次 JSON 报告（或 spec 文本）指针与长度 |
| `bob_spec` | `(topic_ptr: *const u8, topic_len: usize) -> usize` | 查询语言规范，结果写入 report 缓冲区并返回长度 |
