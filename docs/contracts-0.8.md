# 0.5.1–0.8.0 接口与数据格式

[返回开发规格](development-0.8.md) · [验收用例](acceptance-0.8.md)

下文定义未来实现。示例使用虚构模型、虚构热键和数学合成动作。0.5.0 尚不能读入这两类新文件，勿放入当前 data 目录。

## 1. 档案演进

0.5.1 沿用 `profiles.v1.json`。0.6.0 首次引入 `profiles.v2.json`，schemaVersion 为整数 2。0.7 和 0.8 在 v2 中增加可选字段，读取器不认识任何字段时只读保护，提示最低可用功能版本，禁止删除未知字段后重存。每版回退前取该版最后一个可读副本。参考[完整示例](examples/profile-v2.json)。

### 1.1 读取、合并与迁移

1. 在指定 Storage.directory 中优先读取 v2。若已存在但无效、字段未知或版本更高，保留原件并显式进入保护状态。禁止静默回落并覆盖。只有 v2 缺失时才读取 v1，再缺失才取原 settings.json 或内置默认。沿用 profiles.unique 拒绝重复键。
2. 0.6 首次迁移先验证旧档案，在内存逐个处理 defaultProfile、models 及 people。先解析旧版别名 smoothingMs、gain、bindingNotes。继承旧默认后，将每个旧模型的 head_gain 分别复制给 axes.X/Y/Z.gain，将 blink_gain、eye_open_gain 分别复制给 eyes.left 和 right。已有 blink_zero、peak、neutral 等个人数据不丢失。旧增益键只在 v1 入口读取，不与新值叠加。v2 序列化只输出新键。为旧 GUI 保留的内部兼容字段不得再次参与计算。
3. 全局字段与个人字段沿用 0.5.0；全局只含 udp_port、vts_port、fps、source_ip、phone_orientation。个人数据索引顺序为 people → activePerson 所指名称 → 方向 → head_zero、gaze_zero、blink_zero、neutral、peak。无匹配方向用无校准基准，不借用其他人的数据。架构上用明确的字段白名单替代从 Settings 排除若干键后全部落盘的逻辑。
4. 先加载内置默认，深合并 defaultProfile，再合并 models[modelID]。对象按键递归，列表整体替代，禁止把两个规则列表拼起来。应用临时测试覆盖只发生在发送前。模型 ID 统一为 32 位小写十六进制，大小写归一后重复则拒绝。未识别模型强制兼容模式、清空通道、规则和绑定备注、关闭身体。defaultProfile 不存真实动作目标。新增字段在 v2 内可缺省，缺省即关闭、恒等或下表默认值。
5. 先完整校验临时对象，再写同目录临时文件，回读校验，备份上次有效版本，最终原子替换。首迁保留原 v1。每次跨 0.6/0.7/0.8 首次写入前分别保留 `profiles.before-0.7.0.json` 等版本备份，仅备份一次。写失败继续使用上一有效档案并显示未保存。回退先退出程序，保存当前版本副本，0.5.x 使用保留的 v1，0.6/0.7 恢复对应备份为 v2。不要删除 VTS 参数或改令牌。
6. 导入使用只读预检，列出变更模型、将注册的输入数和失效绑定。停止连接后才替换，所有导入动作回预演。默认导出剔除个人校准、来源 IP、热键目标与本地路径，规则仅导出阈值，动作为 `{"kind":"preview"}`。用户可另选含个人校准的本地备份。绝不导出 tokens.json、运行状态、录制内容或授权标志。

### 1.2 v2 新字段及范围

所有数值须为有限 JSON 数字，布尔与整数分开校验。字符串按 UTF-8 读写，禁止任意表达式、脚本和外部命令。旧字段范围继续以 Settings.validate 为准。除说明外以下均为模型字段。

| 起始版 / 字段 | 类型与范围 | 缺省与约束 |
| --- | --- | --- |
| 0.6 axes.{X,Y,Z} | gain 0.1–3，deadzoneDeg 0–5，points 为 2–12 对数字 | 1、0、[[0,0],[30,30]]。见 M1 |
| 0.6 stability | enabled，windowMs 整数 100–500，lockDeg 0–2，unlockDeg 0–5，releaseDps 5–180 | false、250、0.35、0.55、30。unlockDeg 必须大于 lockDeg |
| 0.6 recoveryMs | 整数 0–500 | 0 禁用，推荐开启值 150 |
| 0.6 eyes.{left,right} | blinkGain、openGain 各 0.1–3 | 1.2、1。增益作用于模型侧 |
| 0.6 eyes.gazeDeadzone、holdClosedMs | 0–0.2，整数 0–300 | 默认都为 0，保持时间为零时沿用原视线管线 |
| 0.6 mouthGate | enabled、close、open | false、0.04、0.08。0 ≤ close，close+0.02 ≤ open ≤ 1 |
| 0.7 mouthEnhanced、microGain | 布尔、0–1 | false、0 |
| 0.7 rules | 数组，最多 32 条，模型内 ruleID 唯一 | []，每项遵循下表 |
| 0.8 body.axes.{X,Y,Z} | enabled，ratio −1…1 | 全关，比例依次 0.40 / 0.25 / 0.35 |
| 0.8 body.followMs、returnMs | 整数 0–1,000 | 120、250 |
| 0.8 body.breath | enabled、bpm 4–40、amplitude 0–1 | false、12、0.5 |

规则字段：

| 字段 | 约束 |
| --- | --- |
| ruleID、group、priority、enabled | ID 与组名用 1–32 个 ASCII 字母、数字、下划线或短横线，priority 为 0–100 整数。enabled 仅指参与评估 |
| kind | all 或 doubleBlink。后者使用 E1 的固定时间窗，conditions 为空，holdMs=0，每个双眨眼事件为一个脉冲，释放后进入冷却 |
| conditions | all 包含 1–8 项，每项 feature、op、enter、exit。gte 的 exit < enter，lte 的 exit > enter。绝对偏航用 0–180 度，其他输入在 0–1 内 |
| feature | 52 项校准后同名特征，或 mouth、openEyeLeft、openEyeRight、absYawDeg、meanBrowDown、maxNoseSneer、meanMouthFrown、meanEyeWide、maxMouthSmile、diffMouthSmile、meanMouthSmile、meanCheekSquint、diffBrowOuterUp、maxBrowOuterUp。diff 表示左右差绝对值 |
| holdMs、releaseMs、cooldownMs | 整数，分别 0–5,000、0–2,000、0–60,000。服务端限制独立生效 |
| action | preview 无额外字段。hotkey 要求 hotkeyID 和 type，后者限 TriggerAnimation 或 ToggleExpression。expression 要求 expressionFile、fadeTime（0–2 秒）及对应的手动恢复热键 hotkeyID。只接受当前模型枚举所得的目标，导入后重新匹配 |
| 会话状态 | 外发许可、实时/回放源、计时器、冷却、去重集、模型代次、录制路径、测试与校准草稿皆不持久化 |

<a id="vts"></a>
## 2. VTS 会话与规则输出

沿用现有插件身份、令牌和本机 ws://127.0.0.1:8001，端口可配置，proxy=None。一个连接只由一个线程读写，业务层只投递命令。VTSClient.request 与 drain_events 共用消息分派函数，事件先分流，普通响应按 requestID 且核对 messageType。请求不得复用 ID。下面每行展示独立请求示例，只有枚举和状态查询可在预演中使用。目标 ID 为占位值，实际须从当前模型读取。

```json
[
  {"apiName":"VTubeStudioPublicAPI","apiVersion":"1.0","requestID":"llf-101","messageType":"HotkeysInCurrentModelRequest","data":{}},
  {"apiName":"VTubeStudioPublicAPI","apiVersion":"1.0","requestID":"llf-102","messageType":"HotkeyTriggerRequest","data":{"hotkeyID":"11111111111111111111111111111111"}},
  {"apiName":"VTubeStudioPublicAPI","apiVersion":"1.0","requestID":"llf-103","messageType":"ExpressionStateRequest","data":{"expressionFile":"example.exp3.json"}},
  {"apiName":"VTubeStudioPublicAPI","apiVersion":"1.0","requestID":"llf-104","messageType":"ExpressionActivationRequest","data":{"expressionFile":"example.exp3.json","active":true,"fadeTime":0.2}},
  {"apiName":"VTubeStudioPublicAPI","apiVersion":"1.0","requestID":"llf-105","messageType":"ExpressionActivationRequest","data":{"expressionFile":"example.exp3.json","active":false}}
]
```

**枚举与校验**　示例数组只为便于校验 JSON，线上每条单发。认证 → 订阅 ModelLoadedEvent → 查询 CurrentModelRequest → 应用档案 → 复核输入 → 按需枚举热键。读取 modelLoaded、modelID、availableHotkeys[].{name,type,file,hotkeyID}。UI 展示名称与类型，同名按 ID 区分。禁用无模型、ID 不符、类型变化或目标消失的条目。事件不可用时沿用两秒轮询。触发前要求当前模型信息足够新，若超过 250 ms 先刷新；复核期间超时就丢弃事件。VTS 执行动作的请求没有原子绑定主模型 ID 的字段，模型瞬间切换仍有竞态。严格按 ID 调用，不按同名回退。

**调度**　每个事件带 ruleID、目标、动作类型、产生时间及四个代次。发送前再次核验外发许可。待发动作最多 8 个，相同目标合并，切换动作只保留一次。新的触发排队超过 250 ms 即丢弃并计数。到期的连续注入优先，其次是本插件已开启表情的释放，再处理单次动作和查询。不能因 60 Hz 请求持续到期而饿死释放；每次完成注入后至少检查一次待释放项。压力过高暂停新触发并展示原因。VTS 每个参数需至少每秒刷新一次才能保持控制。不得自行把事件队列的积压当作需要补发的动作。

**按住型表情**　先查询目标是否已激活。已由用户开启时不接管。否则请求 active=true，确认成功后记录本会话、当前模型、文件和持有规则。相同目标按规则引用计数，最后一个退出后才发 active=false。只释放本插件明确开启且仍属当前模型的目标。停止时先禁用新动作，最多留 500 ms 给可确认的释放，再关闭连接。断网、模型变化、手动切换或请求状态不明时，停止自动写入并显示待人工检查的表情与恢复热键，不跨模型清理。规则开关关闭后若仍有活跃表情，在 UI 保留“恢复本次表情”入口。

**冷却与错误**　官方 API 正文以 5 帧描述热键节流，并写明服务端队列容量为 32；ErrorID.cs 对 203 的注释写成 5 秒。二者有差异。应用使用自己的动作冷却并以实际响应裁决，不能假设稳定可用的固定频率。不得在超时后盲重试切换动作。

| 响应 | 行为 |
| --- | --- |
| 200 队列满 / 203 冷却中 | 放弃本次，分别暂停全局或同目标新触发 1 秒或 5 秒（本地保守值），正常参数发送继续 |
| 201 / 202 / 204 | 刷新模型及热键清单，禁用失效绑定，要求重选 |
| 205 / 206 / 207 / 208 | 记录状态或目标不支持，回到预演，禁止用道具 ID 替代 |
| 600 / 601 / 650 / 651 / 652 | 状态查询或表情激活失败，标记文件或模型不可用，不自动切换热键补救 |
| 授权失效、超时、回复目标不符 | 标记未确认，关闭实际触发。传输故障按原连接策略恢复，不重放历史事件 |
| 自定义参数 352 / 355 / 356 | 同名或额度冲突，保留可用部分，列出缺失项，不自动删除 |
| 注入 453 / 454 | 沿用一次重建与占用暂停逻辑。显示冲突上下文，避免把整批失败误报为头部故障 |

**注册**　将 vts.register 当前按 ExprJawX 特判的逻辑改为统一的参数描述表，字段为 id、min、max、defaultValue、group、enabled。名称 4–32 位字母数字。保留旧 62 个定义及插件身份。身体四项按 B1。仅当 addedBy、范围、默认值都匹配才复用。额度包含以前已建的参数，单插件 100、全局 300。兼容模式不注册，关闭输出不删除。自定义模式可从内部头角计算身体，仍不向 VTS 发送默认 FaceAngle。

<a id="recording"></a>
## 3. 动作文件 LLF v1

[示例片段](examples/head-motion.llf.jsonl) 使用 60 Hz 的 61 个时间点，含首尾共 1 秒。左右角振幅 15°，上下角振幅 10°。序号 18–32 的 TongueOut 为 0.8、JawOpen 为 0.36，适合测试口型、规则预演和原始通道。片段只含数值，未绑定任何设备、模型和个人校准。导入时按当前个人和片段朝向选择相应基准，找不到同向校准则使用中性默认并提示。不得覆盖手机的实际朝向配置。

### 3.1 布局

扩展名 `.llf.jsonl`，UTF-8 无 BOM，逐行 JSON 对象，写 LF，读兼容 CRLF。首行 header，随后一行一帧，末行 end。每行最多 16 KiB，拒绝空行、重复键、非有限浮点数、未知类型及嵌套超限。默认单片上限 30 分钟、250,000 帧或 256 MiB，三者先到者触发正常收尾，预留末行。至少两帧才能播放。单帧只能查看和导出。

| 类型 | 必填字段及约束 |
| --- | --- |
| header | type=header，format=LLF，version=1，layout=arkit-v6-61，unit=us，orientation 取 portrait / landscape_left / landscape_right / upside_down |
| frame | type=frame，seq 为从 0 开始的接纳序号，t 为相对首帧微秒整数，segment 为从 0 开始的连续段号，v 为 61 个有限数值。首帧 t=0，后续 t 和 seq 严格递增。seq 可因队列满跳号。segment 只允许不变或加一 |
| end | type=end，frames 为实际落盘帧数，durationUs 等于最后一帧 t，dropped 为录制队列漏写总数，segments=最后段号+1，recovered 为布尔值。末行之后不接受任何记录 |

v 的序号与 [CSV](arkit-v6.csv) 完全一致。0–51 为原始系数，52–54 为 HeadYaw/Pitch/Roll，55–60 为左右眼旋转，旋转统一为弧度。保存解码后未校准的数值，保留足以往返 float32 的精度；映射时限幅。输入超出 float32 有限范围即拒绝。文件内不允许设备 ID、subject、地址、凭据、热键、路径、外部引用、脚本、图片或音频。

### 3.2 计时、一致性和故障

- 首帧同步占有序号 0 的队列槽位。t 从 monotonic_ns 差值扣除主动暂停时长后转微秒，若发生同微秒碰撞，取上次值加一。暂停期间不分配 seq；恢复时按下一有效帧开始新段，连续多次暂停且没有新帧只增加一段。自然间隔 >1 秒也起新段并保留实际时间差，间隔内按旧策略处理。排队丢失了新段首个候选帧时，下一个成功入队的样本必须携带新段号。
- 正常写入最终名称加 `.part`，保持同卷，每秒 flush 一次。停止后排空，写 end、flush、fsync、关闭、流式复核，然后发布为唯一目标名，禁止静默覆盖已有录制。内部缺失数为 `lastSeq+1−frames`，不得超过 dropped，尾部漏写可使 dropped 更大。序号缺口不表示手机网络丢包。
- 磁盘满、权限错误或写盘超时只终止录制。再次打开库时列出 .part 文件。仅在显式恢复时顺序读取至首条损坏记录前，展示可恢复帧数和损失估计。保留源文件，另建 recovered=true 的新文件，重建 end，dropped 至少反映可知的序号缺口。缺少合法 header、无有效帧或未知版本拒绝恢复。已完成文件损坏时禁止自动跳行后继续向 VTS 输出。
- 读取与导出在后台流式进行，拒绝超限、倒序、段号跳跃、结束摘要不符或校验后被替换的源。回放仅读取选定普通文件，不自动扫描外部目录。缓存限制为两个 1 秒窗口和稀疏索引。A/B 与实时场景均不载入整段动作数组。
- CSV 原始首列为 seq,t_us,segment，随后为通道表中 61 个 channel 名，合计 64 列。对比导出固定前三列，随后每个选中参数按 A_ID、B_ID、delta_ID 展开，delta=B−A。只允许注册表内的列名。缺失值为空，零写 0。输出 UTF-8、逗号分隔、小数点为点，行数与有效帧数一致。不可把未记录的 VTS 响应时间推算为实测指标。

### 3.3 合成样例的数值基准

从第 0 帧到第 60 帧，令 i 为序号，t=round(i×1,000,000/60) 微秒。头部原始值为 yaw=(π/12)×sin(πi/30)、pitch=(π/18)×sin(πi/15)、roll=0，保存 8 位小数。使用 0.5.0 的 Mapper、竖屏、无校准、增益 1、关闭平滑，逐帧读取可得 X 约 ±15.000°、Y 约 ±9.945°、Z 恒为零。Y 的理论振幅为 10°，离散采样没有恰好落在峰顶。不要用精确的 10° 作为采样最大值断言。

第 18 帧进入吐舌状态，第 33 帧退出，共 250 ms。按示例规则在回放预演中，满足 150 ms 持续时间的首帧为第 27 帧（450,000 μs），应记录一次候选，实际热键调用为零。该预演断言属于未来版本；当前只核对了帧值、时间和旧版映射结果。

## 4. 资料与决策依据

下表区分外部接口约束和本文产品设计。触发阈值、档案 v2、LLF 文件、滤波参数及验收阈值由本项目定义，不能当作厂商保证。

| 来源 | 本文使用的事实 |
| --- | --- |
| [Epic iOS 采集设置](https://dev.epicgames.com/documentation/unreal-engine/recording-face-animation-on-ios-device-in-unreal-engine?lang=zh-CN) | 流送头部旋转开关单独决定是否传输旋转 |
| [VTS 模型设置](https://github.com/DenchiSoft/VTubeStudio/wiki/VTS-Model-Settings) · [Cubism 标准参数](https://docs.live2d.com/en/cubism-editor-manual/standard-parameter-list/) | 区分旋转、平移和模型输出，身体与呼吸建议范围 |
| [VTS API](https://github.com/DenchiSoft/VTubeStudio/blob/master/README.md) · [错误枚举](https://github.com/DenchiSoft/VTubeStudio/blob/master/Files/ErrorID.cs) · [热键类型](https://github.com/DenchiSoft/VTubeStudio/blob/master/Files/HotkeyAction.cs) | 热键枚举、执行、表情、配额、续写和错误码。冷却描述差异需在目标版本实测 |
| [VTS 事件](https://github.com/DenchiSoft/VTubeStudio/blob/master/Events/README.md) · [websockets 16.0](https://websockets.readthedocs.io/en/16.0/reference/sync/client.html) | 模型装卸事件和同步客户端单读取者约束 |
| [One Euro 作者调参说明](https://gery.casiez.net/1euro/) | 先调低速抖动，再调快速响应。实际结果取决于信号单位和采样间隔 |
