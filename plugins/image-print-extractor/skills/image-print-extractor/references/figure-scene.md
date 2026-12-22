# 场景与组件

结构化绘图的写法。精确几何、接线、读数、光路和曲线用 `drawing.scene`，由脚本校验和渲染。简写和标注层见[简写与分层绘制](figure-p1.md)。

## 图元

| kind | 主要字段 |
|---|---|
| line／polyline／polygon | points；多边形自动闭合 |
| circle | center、radius；不能非等比例变形 |
| ellipse | center、rx、ry；只用于原图确是椭圆的结构 |
| rect | at、width、height |
| arc | center、rx、ry、start、end；角度单位为度，画布 y 向下 |
| curve | 4 个 points，三次贝塞尔控制点；只能使用有原图依据的趋势／点位 |
| label | at（基线）、text 或 runs、size、anchor（start／middle／end） |

- 每个图元有唯一 id，手写 id 不得含 `/`；主体图元的 object_id 对应 understanding.objects。线型用 stroke_width、dash、arrow（none／start／end／both），填充只能 none／black／white。禁止任意 SVG、脚本、非等比例 transform、颜色、渐变和艺术纹理。
- 画布宽高 50–1200，白底黑线，线宽至少 0.5 场景单位。单主体优先 400×300，多主体按含义横向或纵向布局，不靠拉伸满足比例。写 `"width":"auto","height":"auto","fit":{"margin":12}` 时按内容外框确定画布，写数值时视为上限。图元、标签或箭头越界会阻止绘图并给出外框。
- scene.structure 与 understanding 一致，objects、connections、labels、arrows 必须对应原图。connections 为主体 id 对，如 `["battery","resistor"]`，导线图元标相同 connection。arrows 每项记 element_id、direction（画布方向向量），双向另记 both:true。
- 几何自动检查：`geometry:[{"kind":"parallel","elements":["a","b"]}]`，另支持 perpendicular、equal_length。circle／square 主体有防变形检查。明确的单调趋势用 `curves:[{"element_id":"curve","trend":"increasing","x_direction":1,"y_direction":-1}]`，trend 也可为 decreasing。
- 相切、共线、交点、角度、中点、坐标刻度、极值、分段、开关状态、电源极性、液面、仪器顺序等记入 facts 并逐项目视检查，不宣称通用几何或科学证明，不生成原图没有的曲线数据。
- 预览：`python -X utf8 <skill-dir>/scripts/figure_components.py preview scene.json --output-dir work/preview`，只用于自查，不得作为复核输入。

## 标注与字体

- labels 每项用 id、target 及 text／runs，label 图元用 label_id 和相同 object_id。上下标写 `{"text":"R"}`、`{"text":"1","script":"sub"}`，上标为 sup，不写成 R1。图内化学标注按视觉上下标排版。
- 默认自动定体：纯字母的物理量、点名、线段名（R、P、AB、θ）斜体；数字、单位、含数字的文字、`+`、cm／sin 等正体；中文用系统中文字体。化学式（Na、Cl、Fe、CO₂、H₂O、Ca(OH)₂、KI、KOH、KSCN）自动正体，`v₀t`、`R₁+R₂`、`AB₁` 保持斜体。O₂ 等其他只含单字母元素的化学式须显式标注。图元或 run 可加 `"style":"italic"` 或 `"upright"`，如 `{"text":"N","style":"upright"}` 表示单位牛。style 不参与内容比对。上下标字号和基线由脚本固定（下标 70%、下沉 25%，上标上抬 40%），不手动缩小 run。
- 拉丁标注用随包 STIX Two Text（`assets/fonts/`），缺失时依次找 Times New Roman、Latin Modern、Liberation Serif，再回退无衬线并标 `font_fallback:true`，不得忽略。缺中文字体时传 `--font`，不得以方框、乱码或删除标签代替。传入 `--font` 时所有标注都用该字体（无斜体），不记降级。

## 组件、导线与节点

电路图和常见实验装置优先用组件，由 `figure_components.py` 展开后走同样的校验。类型和参数以 `figure_components.py list` 为准。

- 组件：`{"id":"L1","kind":"component","type":"lamp","object_id":"L1","at":[x,y],"orientation":"h","size":1,"params":{}}`。`at` 为组件中心（axes 为坐标原点），`size` 0.5–3。
- 电路：lamp、resistor、rheostat(slider)、battery(cells, positive, mark_positive)、switch(state, blade_side)、switch_spdt(to)、ammeter/voltmeter(subscript)、motor、meter_dial(ranges, major_ticks, minor_ticks, needle, needle_range, unit, terminals)。画法按教材风格固定（电池长细正极／短粗负极、滑片实心向下箭头、空心转轴开关、正体电表字母、统一线宽），不为模仿原图改用手写图元。滑片端子 `p` 在电阻体上方 24 个单位，开关 `a` 端子在空心圆外侧。
- 实验：beaker(liquid, spout, water_ticks, lid)、test_tube(liquid, angle)、flask(liquid, stopper)、alcohol_lamp(lit)、iron_stand(clamp_y, ring_y, rod_x, rod_top)、thermometer(min, max, major, value, labels)、clinical_thermometer（体温计，另可设 minor、unit）、asbestos_net、axes(length, x_label, y_label, origin_label, x_ticks, y_ticks)。化学装置另有 `funnel`、`separatory_funnel`、`thistle_funnel`、`distillation_flask`、`condenser`、`adapter`、`conical_flask`、`evaporating_dish`、`wash_bottle`、`combustion_tube`、`glass_rod`、`graduated_cylinder`、`dropper`，以及双线导管图元 `glass_tube`。
- 装配：`iron_stand` 以 x = 0 为装置轴，铁圈、石棉网、烧杯、酒精灯、挂钩、铁夹同轴；立杆 `rod_x` 默认 -58，锚点 `base_top` 放酒精灯。`beaker.lid` 为双孔纸板盖，可带 `steam`，`beaker.lid.holes` 支持多孔，`kind:"thermometer"` 表示温度计穿孔。`alcohol_lamp` 有 `fuel` 侧标锚点。同组装置用场景 `templates` 加 `kind:"instance"` 复用。
- 实物电学：`phys_meter`（默认 `show_scale_numbers=False`，导线从下方或侧面接入）、`phys_knife_switch`、`phys_lamp_holder`、`phys_battery`（`arrangement="vertical_series"` 串联，正极帽均朝上；`vertical_parallel` 交替朝向；`style="accumulator"` 三节蓄电池；负号为 U+2212）、`phys_rheostat`、`phys_rotary_rheostat`、`phys_resistor`、`binding_post`。`meter_dial` 默认 `range_placement:auto`，大量程外圈、小量程内圈，可调 `inner_label_offset`、`scale_label_size`。
- 方向：电路元件可用 h、h-flip、v、v-flip；实验器材只能 h、h-flip；meter_dial 和 axes 只能 h。
- understanding 中对象的 `kind` 为组件类型时须与 `type` 一致。对象可写 `params`（如 `{"state":"open"}`、`{"needle":1.6}`），与组件参数不一致时报错，用于核对开关、极性和读数。
- 导线：`{"id":"w1","kind":"wire","from":"B1.b","to":"S1.a","route":"hv","via":[[x,y]]}`，端点为“组件.端子”、节点 id 或 `[x,y]`，route 为 direct／hv／vh／manual／curve。两端都带 object_id 时自动生成 connection，否则必须写。节点：`{"id":"j1","kind":"junction","at":[x,y],"object_id":"j1"}`。符号电路导线只走 0°/90°，线宽 1.0，禁止 `curve`；实物接线优先 `route:"curve"`，线宽 1.5。
- 组件展开后的图元 id 为 `<组件id>/<部件>`，引用管口、液面等时用它。组件内部文字和箭头带 `symbol:true`，不登记在 understanding 中。题目自身的标注（L₁、S、甲、乙等）仍按 label 登记。

## 导管深度

含导管的装置在 understanding.tube_depths 独立列出管口与液面，例如 `[{"tube":"inlet","surface":"level","end":"last","submerged":true}]`。取展开场景中 line 或 polyline 的编号；液面为水平两点，管口选 first 或 last（默认）；端点须在液面水平范围内，落在液面线上视为不确定。submerged 按原图写，不按理想接法修正题设。高低、连通和密封仍需目视复核。

## 作答留白

在单图或子图 understanding.blank_regions 声明成图上 1–32 个净空矩形，如 [[0.82,0.62,0.91,0.83]]，坐标从左上角起按宽高归一化，避开文字、虚线和接头。按成图位置核实，不套用原片坐标。程序只查框内有无深色像素，位置和完整性由宿主检查。

## 自动校验

以下由脚本检查，报错时改绘图数据，不绕过：

- 电路须有连接，仪表须有读数，坐标曲线须有关键点真值（`enforce_key_facts=True`）。`meter_dial`／`phys_meter` 读数容差 `< 0.5 * min_division`，`wired_terminals` 与量程一致。
- 等效印刷宽度下主标注 ≥ 1.8 mm，上下标与 `small` 小字 ≥ 1.3 mm，线宽 ≥ 0.12 mm，标注净空 ≥ 0.25 × 字号（`check_print_readability()`）。单图按约 80 mm、图组按约 150 mm、Word 按实际显示宽度。不替代 Word 页面目视检查。
- 导线共端夹角 ≥ 12°（或重合 < 15%），不得在非节点处交叉、穿过断开的开关、灯泡玻璃泡、底座、视窗或误触端子（`gap_box` 等禁区）。
- 器材不得互穿：立杆、支臂不入容器与酒精灯，火焰不入石棉网或铁圈，灯不沉入底座，气泡在液面下（`monotonic_radius`）。
