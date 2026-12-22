# 简写与分层绘制

图元、组件和自动校验见[场景与组件](figure-scene.md)。不适用以下简写时直接写 scene。

### 串联电路

先从原图独立读取器件、状态及连接方向。可用 drawing.recipe.series 描述单环串联布局，按从左到右顺序放置 2–8 个元件，程序补齐下方回线。每个元件从 a 端进、b 端出。若实际接线方向不符，直接使用原有 scene。其他电路见下方布局规则。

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

同题器材优先共享模板。在 figure_task.scene_templates 下以名称保存不含 structure 的场景。各图独立提供 understanding，并引用同一模板。仅允许通过 params 修改已存在的组件参数。例如把 jar 设为 reagent_bottle，共用瓶身和液面，分别传入以下两个对象作为 drawing。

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
2. drawing.generated_png 指定宿主底图。受力图每个力用末端箭头直线，作用点分别提供 anchors 或 snap，核对方向、起点、对象及文字。drawing.overlay 包含 background_sha256、scene 及 anchors 或 snap。哈希取规范化底图的实际 SHA-256。
3. scene 采用固定宽高，宽高比与底图误差不超过 0.5%，不使用自动裁边。手动 anchors 与自动 snap 合计至少一个点，手动点为场景坐标对，必须同时落在叠加图元的控制点或文字定位点及底图墨线附近。
4. 通过校验后以深色优先合成为 PNG。逐图核对遮挡、方向、印刷尺寸、文字对齐和原图含义。底图变化、锚点失配、标注过小都不得直接通过。该功能不能自动识别底图中的所有器材。只移动文字或换标注层见[重试、返修与复用](figure-repair.md)。
5. 例如，底图为 800×600，叠加层为 400×300，箭头起点 [230,150] 对应底图 [460,300]。

## 补充布局与校验

- 电路简写 `{"parallel":[["E","S"],["A"],["B"]]}` 将各行从左至右跨接 L、R 母线。源图 objects 须另含 L、R 两个 node 及所有器件，connections 逐条列出各行首尾与母线、行内器件的连接。支持 3–6 行、每行 1–5 个器件。仅适合各行 a 端在左、b 端在右的结构。
- 实物简写 `{"physical":["E","S","A"]}` 按顺序排 2–7 个实物组件，另录 connections 和 terminal_connections，例如 `[["E.b","S.a"],["S.b","A.a"],["A.b","E.a"]]`。最多 16 对。自动分配内外层与上下两侧。共用端子、同列端子、两侧仍有交叉、器件遮挡或无法满足打印尺寸时用显式 scene。
- function 或 coordinates 的 recipe 可用 `{"axes":{"x_range":[0,4],"y_range":[0,16],"x_major":1,"y_major":4},"plots":[{"id":"f","coefficients":[1,0,0]}]}`。objects 含 ax（axes）及 f（curve），在 understanding.data_space.key_points 独立记录如 `[{"element_id":"f","point":[2,4]}]`。系数从高次到常数，最高三次。实测数据改用 points，横坐标严格递增。每图最多 8 条曲线。普通简写两轴从 0 开始。跨象限见下方 data_ticks。间断处应分别记录独立曲线，禁止跨断点连线。非函数曲线或越界用显式 scene。
- lens 的 style 为 convex 或 concave。lever 的 pivot 为从左端算起的支点比例。electrolytic_cell 的 liquid 为液位比例，left_end、right_end 为局部纵坐标，向下为正。按原图记录 left_immersed、right_immersed 或洗气瓶的 in_immersed、out_immersed。保留题设错误。
- 混合图 overlay 可用 `"snap":[{"id":"line","radius":14}]`。仅对带末端箭头的直线沿轴在预估起点前后搜索，半径大于 0 且不超过 24 个场景单位。先核对目标和方向，附近有无关墨线时改用手动锚点。`"label_positions":{"force":[[510,248]]}` 按图元 id 指定最多 16 个备选位置。先试原位，再按序避让，核对 attempts 中 registration 与实际预览。若失败只修正该图。

## 按原图数据绘制

- axes 可用 `{"x_range":[0,10],"y_range":[0,4],"data_ticks":{"x":[3,6,10],"y":[4]},"guides":[[3,4],[6,4]]}`。刻度值直接使用数据单位。guides 每项须对应独立关键点。可加 grid_step 两轴步长、decimals 各轴小数位、x_label 和 y_label。折线使用 points，只有原图明确标注所有顶点才加 markers 为 dot。两轴包含 0 且有正区间时允许负值，刻度文字压线可设置 frame_ticks 为 true 移到外框。原图中的区间端点、坐标单位及刻度精度不得随意修改。
- 柱状图使用 coordinates 和 `{"bars":["a","b"]}`。understanding.objects 含 ax 和各柱，data_space 含 maximum、可选 minor 和有序 bars 数组，例如 `[{"id":"a","value":1},{"id":"b","value":3}]`。labels 的 title 和各高度首个 tick_a、tick_b 指向 ax，分类标签 a、b 分别指向同名柱。检查离子电荷、数字下标及单位。复杂组合柱、负值和截断纵轴使用显式场景。
- force 或 motion 可用 `{"pulley_pair":["m","f","r"]}`。仅适用绳头固定于天花板，绕动轮下侧再绕定轮上侧，自由端向下。m、f 为半径 20 的 pulley，params.mount 分别为 moving、fixed，r 是 rope。独立填写 rope_path 为 ["ceiling","m","f","down"] 和 supporting_strands 为 2。绳端方向不同、轮数不同或需悬挂物时另建显式场景。
- 箭头搜索遇到两段分离墨线时缩小 radius 或人工给出 anchors，不自动选最近轮廓。
