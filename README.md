# bobwasm

将 [Bndrwe/bob](https://github.com/Bndrwe/bob)（面向 AI Agent 的 3D 建模与渲染引擎）编译为纯 WebAssembly（`wasm32-unknown-unknown`，仅 **747 KB**，零外部依赖），支持在浏览器和 AI Agent 中**直接执行 Bob `.pipe` 脚本生成标准 GLB 模型**，并用 Three.js 实时渲染 3D 场景。

## 核心特性

- **零服务器即开即用**：提供单文件版 `dist/bob-studio-standalone.html`（436 KB）与 `dist/bob-wasm-standalone.js`（423 KB），内置 gzip+Base64 的 `bob.wasm`，直接 `file://` 双击打开即可运行。
- **毫秒级 GLB 生成**：纯客户端运行 CSG 布尔切割、倒角、齿轮、曲面与 PBR 材质导出，典型模型 5~90 ms 内输出二进制 `glTF`（GLB）。
- **Agent 友好**：每次调用同时返回结构化自检报告（零件列表、面数、顶点数、水密性 `watertight`、体积、包围盒、警告与精确行列报错），并内置 `BobWasm.spec()` 语法查询。

## 快速开始

### 1. 无服务器直接体验（推荐）
直接双击用浏览器打开：
- `dist/bob-studio-standalone.html`

### 2. 本地 HTTP 服务体验
```bash
python -m http.server 8080 -d dist
```
浏览器访问 `http://localhost:8080`。

### 3. 在 HTML / Agent 中调用
```html
<script src="./dist/bob-wasm-standalone.js"></script>
<script>
  (async () => {
    await window.BobWasm.init();
    const res = window.BobWasm.evalToGlb(`
      plate = box(4, 2, 0.4) | bevel(vertical, 0.3, segs=6) | cut(cyl(0.5, 0.6, segs=64)) | mat("steel", metallic=1, roughness=0.3)
    `);
    console.log(res.ok, res.glb.byteLength, res.parts);
  })();
</script>
```

详细接口说明与 Three.js / Agent 集成示例见 **[docs/API.md](docs/API.md)**。

## 从源码重新编译

环境要求：Python 3.9+、Rust（需安装 `wasm32-unknown-unknown` target）。

```bash
git clone --depth 1 https://github.com/Bndrwe/bob.git bob
python build_wasm.py          # 编译输出 dist/bob.wasm
python bundle_standalone.py   # 打包零服务器版 standalone JS & HTML
```

## 目录结构

| 文件 | 说明 |
|---|---|
| `build_wasm.py` | 将 Bob 源码转译为 Rust 并编译为 `dist/bob.wasm` |
| `bundle_standalone.py` | 将 `bob.wasm` gzip+Base64 内联打包为无服务器版本 |
| `dist/bob.wasm` | 编译后的 WebAssembly 核心引擎（747.5 KB） |
| `dist/bob-wasm.js` | 标准 ES Module 封装（配合 HTTP 服务使用） |
| `dist/bob-wasm-standalone.js` | 零服务器独立 JS 库（423 KB，支持 `file://` 与 Node.js） |
| `dist/index.html` | Three.js 3D 交互页面（HTTP 模式） |
| `dist/bob-studio-standalone.html` | 单文件 Three.js 3D 交互页面（双击直接打开） |
| `docs/API.md` | 完整接口文档与集成指南 |
