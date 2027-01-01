# LiveLinkFace-VTS 开发规格与验收计划 · 0.2–0.5

状态为待实现。基线为 main 的 `cb9df87`（0.1.5）。本文中的版本、阈值、文件名和模块划分是开发建议。协议约束见文末来源，实测数据仅适用于注明的测试。交付上限为 0.5.0。

## 1. 用户应该得到什么

用户用 iPhone 的 Live Link（ARKit）模式发送数据，先在电脑上看见自己的动作，再检查 VTS 是否收到对应输入，最后确认 Live2D 模型能否表现。普通模型沿用原有配置，高级模型可以逐项启用额外输入。换模型时保留个人校准，同时切换模型专属调节值。

| 版本 | 交付物 | 完成标志 |
| --- | --- | --- |
| 0.2.0 | 收包诊断、独立预览、分组平滑 | VTS 离线也能看吐舌，能区分手机中断与 API 阻塞 |
| 0.3.0 | 52 路 ARKit 自定义输入 | 能按需创建、验证、重连复用，普通模式不创建参数 |
| 0.4.0 | 多帧校准、口型组合、自适应滤波 | 个人动作范围可重复校准，能用相同输入比较滤波效果 |
| 0.5.0 | 模型档案、动作测试、界面整合 | 两个模型往返切换不串配置，能分段定位动作未生效的原因 |

保留 Windows、Python、Tkinter、websockets 16.0、局域网 UDP 和本机 WebSocket。项目启动脚本默认 Python 3.11，本机还有 3.14 环境。发布前分别验证。0.5 不包含 MetaHuman Animator、音频音素识别、真实头部平移、舌头方向追踪、修改模型美术、自动写入 VTS 模型文件或 EXE 发布。现有数据只有旋转和表情，不能凭旋转可靠恢复三轴位置。

## 2. 基线和容易误判的地方

| 源码入口（0.1.5） | 已有行为 | 改造时注意 |
| --- | --- | --- |
| [bridge.py](../bridge.py) 的 decode_packet、BLENDSHAPES | 严格解析 v6，得到 52 个系数与 9 个旋转量 | 顺序见随附 [通道表](arkit-v6.csv)，序号从 0 开始 |
| Mapper.map、Bridge.calibrate | 生成 19 个候选输入，单帧校准 | VTS 只收到其支持的子集。通道存在不等于模型有绑定 |
| Bridge._receive、snapshot | 首个有效来源锁定 2 秒，记录最近任意包与有效帧 | 非法流量不能续期有效来源，帧号不能直接当作唯一序号 |
| Bridge._send、VTSClient.request | 请求逐个等待回复，预览在发送逻辑中产生 | 授权等待最长 120 秒。非匹配 ID 的消息被跳过，接入事件前必须改路由 |
| [app.py](../app.py) 的 _adjust、tick、main | 8 个表头，100 ms 刷新，现有自检只加载 tests.test_bridge | 增加测试模块时同步改自检发现范围，或以 unittest discover 为发布门槛 |
| [测试](../tests/test_bridge.py) | 已覆盖解包、校准、模拟 VTS、真实回环 UDP、断连和拒绝授权 | 当前模拟服务不提供 TongueOut，已有负例须保留并补正例 |

历史界面曾显示有效 4060、无效 4276、发送 3576。无效是解码失败次数，发送是成功的注入请求数。采集和发送时钟独立，三者不能相减计算丢包。没有当时的分类记录，不能据此断言网络或模式是根因。

## 3. 目标架构和实现顺序

```text
UDP → 校验与来源选择 → 最新有效帧 → 映射工作线程 → 最新输出 → VTS 会话
                          ↓               ↓             ↓
                     校准采样窗        只读快照 ← API 状态与统计
                                          ↓
                                      Tk 主线程
```

1. 先为现有 Mapper 和 Storage 固定回归样例，再从 bridge.py 提取 protocol.py、mapping.py、vts.py、profiles.py。保留原导入入口，按版本逐步拆分。Tk 主线程独占控件，锁内仅交换快照，网络、文件、计算在锁外执行。
2. 每个来源保存不可变帧快照（数值字典复制后只读），包含 source_epoch、local_seq、frame_number、subframe、rx_monotonic、values。每次接纳递增 local_seq。只有新帧触发一次滤波，使用接收时间差。模拟源使用独立时钟。输出也带连接代次、档案代次与来源时间，切换后丢弃旧结果。
3. 发送器按设置的 30/60/90/120 Hz 上限读取最新输出，来不及就跳过过期节拍，禁止堆积历史帧。初版保留一次一个在途请求。收回复时先分派事件，再匹配 requestID。空闲时也用有界超时读取事件。仅会话线程调用 recv，重连时清空旧请求与订阅。
4. 停止时先禁止新注入，再取消等待、关闭连接并回收线程。不得在 UI 主线程无限 join。来源切换、校准提交、长断流或档案切换时清空滤波历史和保持值，禁止注入上一人的动作。

## 4. 0.2.0 · 让问题可以重现

### 02-A 接收与诊断

沿用 v6 大端布局。1 字节版本，两个长度前缀 UTF-8 字符串（各自前缀为 uint32，正文 1–1024 字节），随后 `!IfIIB` 和 `!61f`。精确长度为 270 加两个字符串的字节数。验证版本、边界、UTF-8、帧率分子和分母、通道数和有限浮点数。该布局来自本项目与社区实现交叉核对，不能推定 Epic 保证所有版本兼容。

- 将 PacketError 增加稳定 code。按 version、length、encoding、count、timing、nonfinite 分类，另统计 socket_error、other_source 和 accepted。Windows 超长报文错误单独计数并继续接收，其他套接字故障明确显示。保留最近 10 秒窗口及本次累计，按原因限频记录。只保存摘要，不保存原始包或人脸时间序列。
- 来源键沿用 IP、设备、subject。可选指定手机 IP，在解析前过滤。默认保留 2 秒换源间隔。界面分开显示最近任意报文时间和选中来源最后有效帧时间。锁源只用于避免串流，不提供身份认证。
- 先观察帧号、子帧、重复内容和时序变化。时间码可能重复、重置或跨日。默认不按帧号硬丢包。仅在设备样本验证后提供可选去重，切源或时钟跳变重建基线。序号缺口显示为估计值。
- 指标包括有效接收率、成功注入率、距最近有效帧的时间、发送时帧龄、注入请求往返耗时 p50/p95、超时次数。使用 monotonic，滑窗无样本显示“—”。授权、心跳不计入注入统计。帧龄从电脑收到包起算，不能当作摄像头到屏幕的总延迟。

### 02-B 预览、断流和重连

把 _mapped 从 _send 移出。界面以约 10 Hz 读取最新快照，新增吐舌、鼓腮、嘴巴左右、左右眉和视线，显示原始值、处理值、上次成功注入值及时间。保留短时峰值，避免漏看快速动作。离线和授权中仍更新前两列。

沿用超过 1 秒无有效输入的判定。idle 停止写入受控值，VTS 自身还有约 1 秒的释放窗口。hold 只在用户主动选择时重复最后一次有效输出，并标明“保持”。停止、卸载模型或切源优先于保持。空列表报错 450 后改用 APIStateRequest 心跳。连接失败按 1、2、4、8 秒封顶退避，成功后重置。区分连接、授权、枚举和注入超时，拒绝授权后不自动弹窗。

### 02-C 分组平滑

使用 `alpha = 1 - exp(-dt/tau)`，dt 和 tau 都以秒计算。tau 为零或首帧时直通。旧配置保留整体平滑、眨眼独立值、嘴部最多 25 ms 的原行为。新建“低延迟”预设建议头部 60、视线 30、眼睑 8、眉毛 40、嘴部 20、吐舌 25、鼓腮 40 ms。各组可独立恢复，吐舌与鼓腮各设增益，默认 1，范围 0.1–4，最终限幅。笑眼、左右眉与组合口型须在界面标注所用组。

用 60 Hz 阶跃从 0 到 1 验证。第 3 个间隔即 50 ms 时，100 ms 时间常数应约为 0.393，25 ms 应约为 0.865，误差小于 0.01。此处是滤波器响应，不是端到端实测。相同输入在不同发送帧率下应产生相同的采样输出。

## 5. 0.3.0 · 52 路输出与 VTS 契约

### 03-A 输出模式

| 模式 | 发送内容 | 用途 |
| --- | --- | --- |
| 兼容（默认） | 原 19 个候选与 defaultParameters 的交集 | 原有模型零迁移 |
| 扩展 | 兼容输出加勾选的 LLF 通道，可全选 52 路 | 沿用头眼控制，另绑高级嘴型 |
| 仅自定义 | 只发勾选的 LLF 通道 | 与其他插件分工，明确提示不再提供默认头部输入 |

命名为 `LLF` 加通道表中的 PascalCase 名称，例如 LLFTongueOut、LLFMouthPucker。所有 52 个原始输出固定为接收到的系数限幅至 [0,1]，不做个人增益、镜像或滤波。需要处理后的值时使用默认或下节的派生输入，切勿悄悄改变同名通道语义。保留后 9 项作姿态数据，不占用这 52 个注册名额。默认参数按 VTS 返回范围裁剪。

### 03-B 会话顺序

1. 仅连接 `ws://127.0.0.1:<port>`，默认 8001，proxy=None。保持 PLUGIN_NAME 和 PLUGIN_DEVELOPER 不变。优先 AuthenticationRequest，检查 authenticated。无令牌或确认失效才走 AuthenticationTokenRequest → AuthenticationRequest。令牌不写日志。
2. 获取 InputParameterListRequest，分别索引 defaultParameters 和 customParameters，记录 name、addedBy、min、max、defaultValue。仅在启用扩展、连接恢复或显式刷新时核对注册集，不按帧枚举。
3. 新增勾选项时先显示将创建的名称与数量。名称仅用英文字母与数字，长 4–32 字符。说明少于 256 字符。每插件最多 100 个，全局 300 个，包含以前已建但本次未启用的项目。以服务端实际响应为准。默认模式绝不自动创建或删除。
4. 已存在且 addedBy 对应本插件、范围符合契约则复用。其他插件同名或范围异常时列出冲突并跳过，避免同名重建覆盖设置。逐项发 ParameterCreationRequest，完成后重新枚举。部分失败只发送确认可用项，界面显示“已启用 n/m”和失败原因。重连只补缺项，关闭通道仅停止写入。撤销授权可能使该插件创建的参数被 VTS 删除。
5. 每帧合并成一个 InjectParameterDataRequest，mode=set，按 ID 去重，禁止非有限值。active 时 faceFound=true，仅当有有效映射才发。保留控制权需每秒至少刷新一次。不要假定一次能发送多少项，实机验证 19+52 及派生项组合。其他插件已控制的参数不可争抢。
6. 输入存在、请求成功、模型产生动作是三个状态。API 的 min/max 是映射建议范围，桥接器仍须自行限幅。VTS 的模型设置负责从 INPUT 到 OUTPUT 的绑定。

以下为示例请求。实际 requestID 每次唯一，创建完成并复查后才做注入。

```json
{
  "apiName": "VTubeStudioPublicAPI",
  "apiVersion": "1.0",
  "requestID": "llf-101",
  "messageType": "ParameterCreationRequest",
  "data": {"parameterName":"LLFMouthPucker","explanation":"嘴唇前突程度","min":0,"max":1,"defaultValue":0}
}
```

```json
{
  "apiName": "VTubeStudioPublicAPI",
  "apiVersion": "1.0",
  "requestID": "llf-102",
  "messageType": "InjectParameterDataRequest",
  "data": {"faceFound":true,"mode":"set","parameterValues":[{"id":"LLFMouthPucker","value":0.72}]}
}
```

### 03-C 错误分流

| errorID | 处理 |
| --- | --- |
| 8、9 | 区分未认证与缺少权限，暂停受影响操作并提示 |
| 50、51 | 拒绝后停止自动授权，已有请求时等待用户处理，禁止重复申请 |
| 350、351、353、354 | 检查名称、数值、说明和默认名冲突，标记相应项 |
| 352、355、356 | 他人同名、插件限额、全局限额，保留可用部分 |
| 450 | 仅对待机空注入降级心跳，活动载荷为空时检查映射 |
| 451、452、455 | 数值、权重或模式非法，停止错误批次，记录字段名 |
| 453 | 刷新列表并重建一次，仍缺失则停用缺项 |
| 454 | 提示其他插件占用。若无法可靠识别冲突 ID，暂停该批次供用户分组排查，不循环重连 |

## 6. 0.4.0 · 校准和表情

### 04-A 个人校准

保留快速校准。向导按中性、闭眼、睁大眼、张嘴、微笑、鼓腮、吐舌分步进行，后三项可跳过。每步稳定采样 2 秒，至少 30 个不同的已接收样本，排除模拟、保持、测试注入和已判重复的输入。切源中止，帧不足提示重试。校准在滤波前取样，不保存采集序列。

- 中性基准取每通道中位数，旋转先绕参考角展开再统计。眼睑分左右，保留原闭眼误校准保护。以中位绝对偏差提示不稳，阈值按不同通道用实机样本调优。
- 单向通道用动作段 P95 作为高端 h，中性为 b。初始要求 h-b ≥ 0.1，否则该项重试或沿用原值。输出为 clamp((x-b)/(h-b),0,1)。眨眼先归一化闭合量再转开合度。左右和正负方向分别处理，保留视线及转头的符号。
- 在临时档案预览，确认后一次提交。失败、取消或切换设备均保留原档案。重做某项不得覆盖其他项。个人档案按用户选择，不自动通过人脸识别用户。

### 04-B 口型组合

先提供独立撅嘴、漏斗嘴、抿嘴、左右嘴角、上下唇、下巴和舌头原始通道。派生值用校准后的信号算出，最后做分组滤波与限幅。下列是待调试的启发式起点，不能作为音素识别结果。

| 派生输入 | 初始算法 | 范围 |
| --- | --- | --- |
| LLFExprLipSeal | 左右 MouthPress 均值与 MouthClose 取大 | 0–1 |
| LLFExprJawX | JawRight 减 JawLeft | -1–1 |
| LLFExprRound | MouthFunnel 与 MouthPucker 取大 | 0–1 |
| LLFExprWide | 左右 MouthStretch 均值 | 0–1 |
| LLFExprTongue | 校准后 TongueOut 乘独立增益，默认不强制张嘴门控 | 0–1 |

实验口型可开关。令 o 为 MouthOpen，r 为 Round，w 为 Wide，p 为 MouthPucker，f 为 MouthFunnel。A=o(1-r)(1-w)，I=w(1-o)(1-r)，U=p(1-o)，E=wo(1-r)，O=fo。各项乘 (1-LipSeal)，总和大于 1 时按比例缩放。注册为 LLFExprVowelA/I/U/E/O 五个独立 ID，默认值均为 0。中性应接近零，嘟嘴与张圆嘴应能区分。检查闭嘴、微笑、说话、吐舌交叉触发，未达标时保留实验开关关闭。52+5+5 共 62 个自定义名额，默认输入不占此额度。

### 04-C One Euro Filter

首选在头部和视线上进行 A/B，默认保留指数滤波。每轴独立。设 a(f)=1/(1+1/(2πf·dt))，先以 dCutoff 对 (x-xPrev)/dt 做指数低通得到速度 v，再以 f=minCutoff+beta·abs(v) 和 a(f) 平滑 x。dt 用秒，频率用 Hz，minCutoff 与 dCutoff 必须为正。第一帧直通，非正 dt 跳过，断流后重置，角度先展开。与固定滤波二选一，避免叠加。

从 beta=0、两个截止频率 1 Hz 起调。先调低速抖动，再增加 beta 减少快速动作拖尾。角度和归一化系数分开调。用同一组静止噪声、慢速、快速阶跃样本比较静止标准差、到目标 90% 时间和过冲。默认升级门槛建议为静止标准差不高于旧基线、快速动作 t90 至少缩短 20%，未达到则维持可选。

## 7. 0.5.0 · 模型档案与动作测试

### 05-A 模型识别

认证后发送 EventSubscriptionRequest，data 为 `{"eventName":"ModelLoadedEvent","subscribe":true,"config":{}}`。随后 CurrentModelRequest 取得初始 modelLoaded 和 modelID。每次重连重新订阅。事件不受支持时每 2 秒查询一次并保留手动刷新。收到装卸事件时暂停旧档案注入、取消动作测试、增加代次，重新查询当前模型，丢弃旧代次返回的结果。没有模型时仍可看手机预览。

使用 Live2DParameterListRequest 读取当前模型的参数 ID（name）、范围、默认值与当前值。它与 InputParameterListRequest 的追踪输入列表分开展示。根据 Cubism 标准 ID 给出绑定建议，如 MouthOpen → ParamMouthOpenY、MouthSmile → ParamMouthForm。舌头和高级嘴型按模型实际 ID 选择。仅凭名称、参数存在或成功注入无法判定绑定已完成。由用户在 VTS 模型设置完成映射，桥接器不写模型文件。

### 05-B 配置契约

沿用 Storage 的 data 目录与 --settings-dir。旧 settings.json 在首次迁移前保留，新增 profiles.v1.json，按 schemaVersion 迁移。令牌仍只在 tokens.json，禁止导出。示例为最小档案，示例模型 ID 仅用于测试。

```json
{
  "schemaVersion": 1,
  "activePerson": "person1",
  "people": {"person1":{"neutral":{"TongueOut":0.02},"peak":{"TongueOut":0.82}}},
  "defaultProfile": {"mode":"compat","channels":[],"filter":"ema"},
  "models": {
    "0123456789abcdef0123456789abcdef": {
      "mode":"extended",
      "channels":["MouthPucker","TongueOut"],
      "smoothingMs":{"tongue":25},
      "gain":{"tongue":1.2},
      "bindingNotes":{"MouthOpen":"ParamMouthOpenY"}
    }
  }
}
```

- 全局保存端口、发送频率、来源策略。个人保存朝向对应的校准值。模型保存输入模式、通道、增益、滤波、反向和绑定备注。共用字段优先级为内置值 → 旧配置基础值 → 默认档案 → modelID 覆盖 → 临时测试。切换个人或朝向时只使用匹配的校准。未知模型采用兼容档案，不套用上个模型。
- 首次将旧 head_zero、gaze_zero、blink_zero 迁入默认个人，保留旧平滑和灵敏度。模拟与测试状态永不持久化。导入只接受已知版本、白名单键、有限值、合法范围和通道，拒绝重复目标及非法 ID。导出可选是否包含个人校准，默认不包含。
- 同目录临时文件写完校验再替换。异常时保留原件和最近一次有效备份，不自动覆盖损坏或未来版本文件。回退 0.1.5 时恢复备份与原程序，关闭扩展输出，保留 VTS 已建参数以免破坏绑定。

### 05-C 工作界面与测试动作

保留顶部手机、VTS、模型三个状态及停止按钮。下方分“实时与诊断”“动作调节”“校准”“模型与测试”。61 路按组筛选，新增只看有变化的通道，明确标识原始、处理、已发送、模型输出。模型输出只在诊断时按需读取，避免逐帧查询。窗口缩放、滚轮和键盘焦点需在 100%、150% 显示缩放下检查。

测试按钮提供左右眨眼、吐舌、鼓腮、嘟嘴和张嘴。默认仅本地预览，明确选择“发送到当前模型”后，由现有发送线程对选中通道执行 0.2 秒上升、0.6 秒保持、0.2 秒回落。其他通道沿用实时数据。没有手机时可独立测试。测试期间显示倒计时，结束后恢复最新有效值，无实时输入则停止写入。停止、断线、换模型或取消立即终止，不恢复过期保持值。测试数据不计入手机统计或校准。

**吐舌排查案例**

1. 观察 TongueOut 原始峰值。若接近零，先检查手机模式、面部可见性与采集，不提高模型增益掩盖问题。
2. 比较处理后 TongueOut 与原始值，排查校准和滤波。LLFTongueOut 走原始通路。需要个人增益时选默认 TongueOut 或 LLFExprTongue。
3. 检查参数列表、上次注入回复、453/454 错误及当前 VTS 输入值。触发单项测试，排除手机影响。
4. VTS 输入变化但模型不动时，核对目标模型、INPUT/OUTPUT、输出范围、表情覆盖和舌头部件。没有舌头参数的模型标为“不适用”，不能判定桥接失败。

## 8. 测试与发布清单

按 02-A → 02-B → 02-C → 03-A/B/C → 04-A/B/C → 05-A/B/C 顺序合入。每项附回归测试，保持上一版本的兼容模式可用。以下为项目根目录下的 PowerShell 命令。GUI 冒烟测试会写入设置，因此使用隔离目录。

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe app.py --self-test --report source-self-test.json
.\.venv\Scripts\python.exe app.py --smoke-test --settings-dir test-results\smoke --report source-smoke-test.json
```

| 编号 | 输入与操作 | 通过标准 |
| --- | --- | --- |
| T01 | 逐通道构造 61 个单热点包，独立固定预期顺序 | 解码逐项命中，52 个自定义 ID 唯一且合规，旋转不误注册 |
| T02 | 无效版本、截断、坏 UTF-8、NaN、超长包、第二来源交替 | 各类计数可解释，选中来源的有效状态不被污染，后续合法包能恢复 |
| T03 | 模拟 VTS 延迟授权 10 秒、延迟注入 200 ms、断线重连 | 预览持续变化，队列不累积，恢复后只发当前值，拒绝授权不重弹 |
| T04 | 30/60/120 Hz 合成阶跃、快速吐舌、关闭平滑 | 满足第 4 节公式。零平滑首帧生效，保持与待机按约定释放 |
| T05 | 模拟服务分别返回有和没有 TongueOut，重连两次 | 有时注入正确值，无时跳过，未启用扩展时创建请求数为零 |
| T06 | 预置同名、配额不足、撤销、453/454、事件插入回复之前 | 不覆写他人参数，不重复创建，不丢事件，不无限重连 |
| T07 | 校准中眨眼、样本不足、极小动作、切源、取消 | 拒绝无效阶段，原配置完整。正常采样后中性接近 0，高端接近 1 |
| T08 | 中性、闭嘴、圆嘴、嘟嘴和微笑样本，静止与快速转头 | 派生值范围正确，元音总和 ≤1，记录 EMA 与 One Euro 指标 |
| T09 | 旧配置、损坏文件、未来版本、导入非有限值，切换 A→B→A | 原件可恢复，A 设置一致，旧响应不覆盖 B，日志与导出不含令牌 |
| T10 | 测试中断网、换模型、停止及恢复，检查界面缩放 | 无残留测试注入，真实输入可接管，关键按钮可操作 |
| T11 | 真机普通模型和带舌头参数的扩展模型各运行 30 分钟 | 记录接收率、帧龄与 RTT 的 p50/p95、错误分类、重连结果、CPU 和内存趋势。无崩溃、持续积压或错模注入 |

每个版本执行全部已有回归和本阶段用例。0.2 覆盖 T02–04，0.3 增加 T01、T05–06 的参数部分，0.4 增加 T07–08，0.5 补齐事件、档案、实机与全部 T01–11。发布记录填写提交、Windows/Python/iOS/Live Link Face/VTS 版本、目标帧率、预设、模型能力、测量值、失败原因和复测结果。无真机或缺模型的项目写“未验证”，不能用模拟通过替代。

## 9. 核对依据与边界

| 资料 | 用于核对 |
| --- | --- |
| [Apple ARKit 系数](https://developer.apple.com/documentation/arkit/arfaceanchor/blendshapelocation) · [吐舌](https://developer.apple.com/documentation/arkit/arfaceanchor/blendshapelocation/tongueout) · [撅嘴](https://developer.apple.com/documentation/arkit/arfaceanchor/blendshapelocation/mouthpucker) · [漏斗嘴](https://developer.apple.com/documentation/arkit/arfaceanchor/blendshapelocation/mouthfunnel) | 表情语义，不能据此推导 UDP 字节顺序 |
| [Epic Face AR](https://dev.epicgames.com/documentation/en-us/unreal-engine/face-ar-sample-in-unreal-engine) · [MetaHuman 实时源](https://dev.epicgames.com/documentation/metahuman/using-a-live-link-face-source?application_version=5.9) | 区分 ARKit 与 MetaHuman 工作流 |
| [PyLiveLinkFace 源码](https://github.com/JimWest/PyLiveLinkFace/blob/master/pylivelinkface/pylivelinkface.py) · [本项目说明](../README.md) | 社区 v6 结构与通道顺序，非官方长期协议承诺 |
| [VTS Public API](https://github.com/DenchiSoft/VTubeStudio/blob/master/README.md) · [错误枚举](https://github.com/DenchiSoft/VTubeStudio/blob/master/Files/ErrorID.cs) · [事件](https://github.com/DenchiSoft/VTubeStudio/blob/master/Events/README.md) | 注册限制、输入枚举、注入、控制权、错误分流及模型装卸 |
| [VTS 模型设置](https://github.com/DenchiSoft/VTubeStudio/wiki/VTS-Model-Settings) · [Cubism 标准参数](https://docs.live2d.com/en/cubism-editor-manual/standard-parameter-list/) | 模型绑定和标准参数范围，实际值以已加载模型为准 |
| [One Euro Filter 作者说明](https://gery.casiez.net/1euro/) · [websockets 16.0 同步客户端](https://websockets.readthedocs.io/en/16.0/reference/sync/client.html) | 滤波调参顺序与单接收者约束 |

外部链接可能更新。每次发版重核参数上限、错误码和目标 VTS 版本。未承诺自定义参数在所有模型自动生效，也未验证全部通道同时发送时的真机性能。
