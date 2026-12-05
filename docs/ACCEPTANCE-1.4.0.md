# 图片印刷体提取 1.4.0 开发验收

基线为 `837f50d524d07b7343004e5a38e0c96106`。候选以本 PR 分支 `feat/redraw-v1.4.0-svg-vector` 提交为准。开发环境为 Windows x64、Python 3.13.0、`Pillow 12.3.0`、`python-docx 1.2.0`、`lxml 6.2.1`、`latex2mathml 3.81.1`、`pypdfium2 5.15.2`、`fonttools 4.69.1`、`PyYAML 6.0.4` 和 `reportlab 4.5.1`。本机 Word 实测渲染版本为 `16.0.20625.20142`，PDFium 为 `159.0.8149.0`，按 `200 DPI` 解码为 RGB。

## 验收矩阵

| 编号 | 结果 | 实测证据与范围 |
| --- | --- | --- |
| A01 | PASS | `tests/test_redraw_v1_4.py::test_a01_default_svg_zero_implicit_png_and_four_format_modes`、`test_a02_confirmation_image_format_parsing` 与 `test_figures.py` / `test_pipeline.py` / `test_redraw_v1_1.py`：默认 `--image-format svg` 下 `<run>-images/`、HTML `figures/`、`--format images` 与 `word/media/` 均零隐式 PNG；审阅图隔离于 `<run>-work/review-previews/`；显式 `png`/`both` 与 `pipeline.py export-format`（`svg <-> png`）确定性转档通过；“Word/高清/打印”诉求保持 `svg` 默认。 |
| A02 | PASS | `test_a04_fonttools_outlining_and_supersampled_png_aa` 与 `test_a04b_mixed_cjk_latin_runs_outlining_and_split`：交付 SVG 全部可见文本默认经 `fonttools` 转为 `<path>` 轮廓（无 `<text` 节点），混排 run（如 `液体a`）在非轮廓模式下正确拆段定体（中文正体 + STIX Italic）；显式 3x 超采样 PNG 包含严格中性灰（`R == G == B`）抗锯齿边缘并通过 `check_black_white()`，有色灰边继续拦截。 |
| A03 | PASS | `test_a03_scientific_and_collision_negative_gates`：覆盖 `meter_dial` 读数容差 `< 0.5 * min_division` 超限及偏离期望值拦截、`wired_terminals` 与 `needle_range` 量程不符拦截、纯符号电路 `route='curve'` 拦截、物理导线穿越断开闸刀间隙（`gap_box`）拦截、标注-图元几何碰撞拦截，以及 `enforce_key_facts=True` 下缺 `terminal_connections` 拦截。 |
| A04 | PASS | `samples/v1_4_redraw/build_s01_s05_samples.py` 与 `test_a07_s01_s05_end_to_end_sample_bundle_builds_cleanly`：基于 `tests/fixtures/redraw_v1_4/manifest.json` 核验本地裁片 SHA-256（`S01–S05`），生成 5 张自包含 `.svg` 与 `s01_s05_vector.docx`（包内仅 5 份 `.svg`，零 `.png`）；通过 `docx_audit.audit()` 与 `consistency()`，并在本机 Microsoft Word `16.0.20625.20142` 导出 3 页整页 PNG 完成视觉对照。 |
| A05 | PASS | `test_a05_word_vector_svg_embedding_audit_and_student_leak_block`：`export_docx()` 在 SVG 模式下仅写入 `word/media/image1.svg`（`[Content_Types].xml` 含 `image/svg+xml`），`docx_audit.document_signature()`、`audit()` 与 `--against` 一致性全部通过；篡改 SVG `viewBox` 宽高比（>2%）与写入脚本标签均被拦截；学生版额外拦截 `block['redraw']['verified_labels']` 中残留的答案片段。 |
| A06 | PASS | `test_a06_svg_group_repair_invariance_and_variants_svg_delivery`：`prepare_repair()` 在纯 SVG 图组局部返修中执行 `verify_unchanged_svg_regions()`，验证未修改子图 `<g data-subfigure-id>` 尺寸与 XML 几何严格一致并拦截篡改；`variants.py` 完成纯 `.svg` 变式图的 `svg_frozen` 冻结及学生版 `.docx` 真矢量交付。 |
| A07 | PASS | `scripts/replay_1_3.py C:\Users\yemao\Documents\Codex\2026-11-30\print-extract-test-1`：`native_json=true`、`native_baseline=true`、`formatted_baseline=true`、`formatted_layout_xml_equal={"word/document.xml": true, "word/styles.xml": true}`，本机 Microsoft Word `16.0.20625.20142` 10 页像素比对 `PASS`。 |
| A08 | PASS | `scripts/validate.py` 输出 `Package checks passed`（5 份清单同步升级至 `1.4.0`）；`python -X utf8 -m unittest discover -s tests -v` 全量 **339 项测试通过（52.277s）**。 |
| A09 | NOT_RUN | 仓库内未直接安装到外部 Codex / Claude 运行时作端到端安装实测；未对完整 12 页扫描 PDF 执行双端真人对话全流程 OCR/token 对比。 |

## 说明与限制

- 本机 `测试-1.pdf` 原文件未放在固定证据目录内（已使用 `scripts/replay_1_3.py` 可选 `--source-pdf` 支持在固定基准目录独立复验 4 项已归档产物 SHA-256、OOXML 结构及 10 页 Word 像素一致性；若挂载 `测试-1.pdf` 可一并校验 `PDF_HASH`）。
- 自动化夹具、Word COM 矢量渲染以及对 `S01–S05` 预览图和 `s01_s05_vector.docx` 渲染页的人工视觉对比分别列明，不以单测替代真实视觉复核或跨宿主安装验收。

## 复跑命令

```powershell
.\.venv\Scripts\python.exe -X utf8 scripts/validate.py
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -X utf8 scripts/replay_1_3.py C:\Users\yemao\Documents\Codex\2026-11-30\print-extract-test-1 --output C:\Temp\replay13_check
```
