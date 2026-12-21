# Scan-assistant 1.6.0｜P1 开发和验收说明

本轮从已合并的 P0 提交 9711063 开始。目标是在题意和科学事实可核验的前提下，优先使用宿主生图，减少重复制作与复核。以下约定适用于原题提取；同类题继续执行自身的独立求解和交付验收。

## 1. 图片生成方式与交付格式

- 先看原图和题干，保留选项原有对错、主体关系、标签、方向及示数。宿主先执行 plan 返回的 host_image_jobs。没有工具或不能确认事实时，保留结构化替代和原授权回退。
- auto 在混合卷中为独立技术图交付 SVG、为宿主图交付 PNG。含位图的合成组保留合成 PNG，组内技术子图仍可保留矢量证据。用户明确要求纯 SVG 时，不把位图改后缀。结果 JSON 的 figure_processing.assets 按图号记录方法、格式、状态、回退原因、预检复用和子图情况。
- 请勿把原题图、手写答案或其他学生资料放入公共样例。预检在输入目录使用隐藏的 .scan-preflight 工作缓存，与输入文件同等保护，不随学生版交付。

## 2. 可直接采用的输入

### 串联电路

先从原图独立读取器件、状态及连接方向。可用 drawing.recipe.series 描述单环串联布局，按从左到右顺序放置 2–8 个元件，程序补齐下方回线。每个元件从 a 端进、b 端出。若实际接线方向不符，直接使用原有 scene。并联、换向、复杂支路及实物电路仍须显式描述。

```json
{
  "figure_type": "circuit",
  "understanding": {
    "objects": [
      {"id":"E","kind":"battery"},
      {"id":"S","kind":"switch","params":{"state":"open"}},
      {"id":"L","kind":"lamp"},
      {"id":"A","kind":"ammeter"}
    ],
    "connections":[["E","S"],["S","L"],["L","A"],["A","E"]]
  },
  "drawing":{"recipe":{"series":["E","S","L","A"]}}
}
```

以上为单图字段片段。仍须提供原图、位置、编号、可重绘性等公共信息。连接事实不匹配时拒绝通过。

### 同题器材模板

在 figure_task.scene_templates 下以名称保存不含 structure 的场景。各图独立提供 understanding，并引用同一模板。仅允许通过 params 修改已存在的组件参数。例如把 jar 设为 reagent_bottle，共用瓶身和液面，分别传入以下两个对象作为 drawing。

```json
[
  {"recipe":{"template":"bottle","params":{"jar":{"mouth":"wide"}}}},
  {"recipe":{"template":"bottle","params":{"jar":{"mouth":"narrow"}}}}
]
```

模板展开后继续核对对象和原图参数，不得从绘图结果反推原题事实。只有当前任务内的模板可用。错误模板按图处理，其他题继续导出。

| 组件 | 参数及边界 |
|---|---|
| four_stroke | stroke 必填，取 intake、compression、power、exhaust；progress 在 0–1 内，默认 0.5。按曲柄和连杆计算活塞位置。inlet、outlet 用于保留原选项明确的气门状态 |
| pulley | mount 为 fixed 或 moving，radius 为 10–60。left、right、axle、pin 可作为连接点，完整绳路仍需核验 |
| reagent_bottle | mouth 为 wide 或 narrow，支持 stopper、liquid。与现有洗气瓶、烧杯分开使用 |
| right_angle | size 为 4–40，用于标记已确认的直角，不自行添加解题条件 |

### 宿主底图与程序叠加

适合主体外形复杂、方向和标注必须准确的教学插画。先让宿主生成不带文字和箭头的白底主体。规范化后以实际 PNG 为基准，不把精确技术图改报为插画。

1. 在 understanding.overlay_facts 中记录叠加层独立事实，至少包含 objects。箭头、文字和几何关系沿用 scene 的校验规则。
2. drawing.generated_png 指定宿主底图。drawing.overlay 包含 background_sha256、anchors 和 scene。哈希取规范化底图的实际 SHA-256。
3. scene 采用固定宽高，宽高比与底图误差不超过 0.5%，不使用自动裁边。anchors 为场景坐标对数组，至少一个点，必须同时落在叠加图元的控制点或文字定位点及底图墨线附近。
4. 通过校验后以深色优先合成为 PNG。逐图核对遮挡、方向、印刷尺寸、文字对齐和原图含义。底图变化、锚点失配、标注过小都不得直接通过。该功能不能自动识别底图中的所有器材。
5. 可直接参考仓库 tests/test_p1_figures.py 的 hybrid 样例，底图为 800×600，叠加层为 400×300，箭头起点 [230,150] 对应底图 [460,300]。

## 3. 性能与复核

| 环节 | 本轮变化 | 仍需执行 |
|---|---|---|
| 场景展开 | 同一次生成的事实检查、印刷检查、渲染共享展开结果 | 每次新输入重查事实 |
| 预检 | 复用匹配的预检图件，绑定场景、原图、字体及渲染环境；损坏时重绘 | 按当前显示宽度重查打印质量，重新对照原图 |
| 图片复核 | review_groups 将 11 项分为 3 组，按图种、组合和叠加层给出重点 | 每组均须显式判断，失败项不能通过 |
| Word 页面 | 重新分页后比较单页内容、引入资源、显示环境、相邻页首尾 | 页数变化或无法可靠比较时重新栅格化，再按原有像素规则判断复用 |
| 用量 | metrics.json 记录各阶段耗时和次数，preview_hits 记录预检命中 | 宿主用量需单独提供，不从本地耗时推算 Token |

复核时可以继续填写完整 checks。也可保留空白 checks 并用 group_checks 对模板中 review_groups 的每个组名明确填写 true 或 false。两种方式不能混用。不得自动勾选，状态、复核人、哈希和 notes 仍须按原规则提交。组内任一项不满足时该组填 false，具体问题写入 notes。合成图重点复核选项顺序、跨图关系、裁切和标注。独立图还要核对所属图种的条件。

## 4. 运行与诊断

在插件 scripts 目录执行。doctor.py 仅使用标准库，不安装依赖。宿主状态由调用侧声明；Office 注册信息不能证明 Word 渲染成功。

```sh
python doctor.py --workflow text
python doctor.py --workflow docx --pdf --host-image available
python confirmation.py parse --ask image --confirmed-word yes --response "Word，按题意重绘，不必保持原图比例"
python figure_components.py preflight source.json --print-target word --output-dir preview
```

确认解析只接受已有记录能证实的一致重复选项。未确认的额外选项保持原有检查。normalized 宿主 JSONL 可提供 request_id、usage、stage 和 seconds，重复请求按 ID 去重。嵌套本地阶段计时不可直接累加，宿主调用累计时间也不等于墙钟时间。

## 5. 验收与边界

- 复现命令为 python scripts/validate.py 和 python -m unittest discover -s tests -v。
- 单环样例从预检到生成共 2 次场景展开、1 次绘制。旧实现对应 6 次展开、2 次绘制。该数据是函数调用数，不用于估算整卷提速。
- 3 页合成 PDF 仅改变第 2 页圆的半径时，重新栅格化 1 页。该测试覆盖 Word 导出后的 PDF 处理阶段。另测字体、页数、分辨率变化。
- 已检查四冲程图、广口与细口瓶、串联电路及带箭头的叠加图。测试使用合成输入及模拟审核回执。真实宿主出图、真实试卷跨模型比较、整卷 Word 视觉验收、Token 与总时间降幅另行验收。
- 后续可扩展滑轮组绳路、自动避障、多支路布局、光学组件和更多实验装置。P2 的跨任务模板复用和并行执行暂不启用。
