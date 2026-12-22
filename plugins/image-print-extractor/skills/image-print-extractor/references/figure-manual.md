# 单独运行绘图命令

优先用 `pipeline.py`，它按相同顺序调用并管理文件名。仅在不使用流水线或排查问题时读取。

source.json 须已完成主体筛选，输出 JSON 与其同目录，所有输出独占创建，不覆盖已有产物。

```text
python -X utf8 <skill-dir>/scripts/figure_workflow.py plan source.json --text-output text-reviewed.json
python -X utf8 <skill-dir>/scripts/figure_workflow.py generate source.json --image-mode redraw [--image-format auto|svg|png|both] [--image-fallback original] --output-dir images --ledger work/attempt1.json --review-template work/reviews1.template.json
python -X utf8 <skill-dir>/scripts/figure_workflow.py complete source.json --ledger work/attempt1.json --reviews work/reviews1.json --next-ledger work/reviewed1.json --output figures-reviewed.json
python -X utf8 <skill-dir>/scripts/figure_workflow.py generate source.json --image-mode redraw --output-dir images --previous work/reviewed1.json --ledger work/attempt2.json
```

1. plan 后先用 text-reviewed.json 输出已完成的正文、公式和表格，再按结果确认一次；没有有效图不询问。`--image-mode` 取 redraw、ignore 或 preserve，`--image-mode`／`--response` 须如实记录当前聊天的选择。
2. generate 可加 `--review-template` 输出预填哈希的模板。reviews.json 的 `reviews` 数组每项含 `figure_id`、`attempt`、`source_sha256`、`reviewed_by:"host_vision"`、`status`、`notes`、`checks`，以及本次格式的证据哈希：svg 填 `svg_sha256` 与 `review_preview_sha256`，png／both 按模板填 `png_sha256` 及 `svg_sha256`。哈希须与台账和实际文件一致。
3. pending_reviews 或 needs_retry 非空时不产生 figures-reviewed.json。只修正 `drawing` 后用 `--previous` 生成第二次，再用 reviews2.json、reviewed2.json 执行 complete。也接受 `--reuse-from`。
4. figures-reviewed.json 交给 export_page.py／export_docx.py。未完成的 figure_task 会被导出器拒绝。

状态依次为 detected、classified、understood、redrawable、generated、validated，异常为 needs_retry、failed。

## 产物说明

- 显式 svg：交付目录只写自包含矢量 `.svg`，内部预览在 `-work/review-previews/`；没有 `scene` 的插图直接回退，不暗中交付位图。auto、png、both 按图写 `.png`。
- SVG 用 `outline_text=True` 通过 `fonttools` 把文字转为 `<path>`，不依赖系统字体，内部保留 `verified_labels` 供审计。PNG 以 3 倍超采样输出，`300 dpi`，抗锯齿边缘严格 `R==G==B`，画布过小时放大至至少 200×150 像素。
- 图组 PNG 与 SVG 出自同一矢量合成树。混合图组以完整 PNG 为正式产物，台账保留 `subfigure_svgs`。`compose_group_tiles` 把同行图注对齐到同一基线，并让位图子图按同行矢量子图高度等比适配。返修时 `verify_unchanged_regions` 核对像素，`verify_unchanged_svg_regions()` 核对 `<g data-subfigure-id>` 几何。
- Word 中矢量图按 OOXML 嵌入：主 `<a:blip>` 指向只存在于 `.docx` 包内的 PNG 回退，`asvg:svgBlip` 指向已验收 `.svg`。不宣称为 Word 原生绘图对象。兼容未带 `image_format` 的历史 1.3.0 PNG 台账。
