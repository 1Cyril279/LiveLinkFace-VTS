# LiveLinkFace-VTS

**用带有FaceID组件的 iPhone 或 iPad 驱动 VTube Studio 里的 Live2D 模型，无需运行 Unreal Engine。**

LiveLinkFace-VTS 是一款免费开源的 Windows 面捕桥接工具。它通过局域网接收 Live Link Face 的 ARKit 数据，再通过本机插件 API 把头部转动、眨眼、视线和口型传给 VTube Studio。你可以为不同模型调节动作幅度、平滑和响应曲线，也可以录下一段动作，反复比较两套设置的效果。

A free, open-source Windows bridge from Live Link Face (ARKit) to VTube Studio. Drive your Live2D model over a local network without running Unreal Engine.

[下载源码](https://github.com/1Cyril279/LiveLinkFace-VTS/archive/refs/heads/main.zip) · [首次连接](#第一次使用) · [动作工坊](#动作工坊) · [常见问题](#排查) · [MIT 许可证](LICENSE)

> **0.8.0 开发预览版** · 基于 [wangkaxds/LiveLinkFace-VTS](https://github.com/wangkaxds/LiveLinkFace-VTS/tree/cb9df87ea9e992a2dc587cb501782e58cba1f3f3) 继续开发。感谢原作者 wangkaxds 和贡献者。此版本由 1Cyril279 维护，保留原项目版权声明和 MIT 许可证。
>
> Python 3.11 和 3.14 各通过 103 项自动化测试。两类真实模型的长时间直播测试仍待完成，详见[验证记录](docs/validation-0.8.md)。

## 主要功能

- **实时面捕**　支持头部三轴、左右眼、眉毛、嘴部、鼓腮和吐舌。模型需要对应的参数绑定。
- **动作调节**　按人和手机方向校准，按模型保存响应曲线、滤波、闭嘴门限与身体跟随设置。
- **表情联动**　通过吐舌、眨眼等动作预演规则，确认效果后可授权触发当前模型的热键。
- **录制与回放**　保存 61 路原始动作，支持慢放、单步、A/B 对比和 CSV 导出。
- **本地诊断**　查看手机输入、处理值和 VTS 注入结果。无需云端转发。

没有手机也能体验。启动后打开 **动作工坊 → 录制库 → 打开随附合成样例**，再到 **回放与对比** 点播放。

## 下载和启动

1. 安装 [Python 3.11](https://www.python.org/downloads/)，保留安装器默认的 tkinter 和 Python Launcher 组件。
2. 下载 [源码 ZIP](https://github.com/1Cyril279/LiveLinkFace-VTS/archive/refs/heads/main.zip)，或点击仓库 **Code → Download ZIP**，完整解压。
3. 双击 **启动面捕.bat**。首次启动会创建工具自己的 Python 环境并安装依赖，需要联网；以后直接双击即可。

保留 BAT 旁边的源码和 `requirements.txt`。BAT 会进入工具自身目录，从快捷方式启动也能找到文件。首次安装好依赖后，运行时只需要手机和电脑处于同一个局域网。

手机需支持 Live Link Face 的 ARKit 面捕。电脑需要安装 VTube Studio 并准备好 Live2D 模型；本项目提供的是面捕转换工具。

## 第一次使用

1. 打开 VTube Studio，载入模型。在设置中打开 **允许插件 API 访问 / Allow Plugin API access**，默认端口为 `8001`。
2. 手机与电脑在同一个局域网。打开 Live Link Face，Capture Mode 选择 **Live Link（ARKit）**，开启 **Stream Head Rotation**。
3. 手机的 Live Link 设置中选择 Add Target，填本工具显示的电脑局域网 IP，端口填 `11111`；回到主画面打开 LIVE 发送。多网卡时，选与手机在同一网段的 IP。
4. 点击本工具的 **开始连接**。VTS 弹出 `LiveLink Face to VTS` 授权请求时，点击 **允许**。
5. 手机和 VTS 两项都正常后，正对手机坐好，**自然睁开双眼并目视正中**，点击 **校准**，再根据模型调整幅度。当前头部姿势和左右眼视线会成为正中位置，同时记录两只眼睛各自的自然睁眼基准。

手机目标 IP 以工具显示的电脑局域网地址为准；有多张网卡时，选择与手机位于同一网段的地址。

校准后，默认睁眼灵敏度下，正常睁眼对应 `EyeOpenLeft/Right = 1`；后续闭眼仍可达到 `0`，单眼眨眼也保留。不要闭着眼或刻意瞪大眼睛校准；检测到接近完全闭眼时会提示重试并保留原校准。校准基准自动保存，与灵敏度滑块分别生效。「清除校准」会同时清除头部、视线和眼睛开合基准。

## 动作工坊

从主窗口右上角打开**动作工坊**。不用连接设备也能试用。在“录制库”打开随附合成样例，切到“回放与对比”，点播放。选择 FaceAngleX 看左右转头，切换 MouthOpen 看张嘴。录制、自动触发和回放外发默认均关闭。

- **头部三轴**显示手机原始弧度、度数、零点、处理后角度与注入结果。眼嘴在动且头部持续为零时，请检查手机上的 Stream Head Rotation。单轴测试在主窗口“模型与测试”中。
- **响应曲线**按模型保存，支持三轴独立调整。主界面头部滑块会联动三轴。“眼嘴与身体”可独立调左右眼、设置双阈值闭嘴、增强口型、开启稳定与恢复过渡。角度不会转成真实位置。
- **动作规则**先选模板，再编辑 JSON、保存和预演。要触发真实动作，请在连接手机和 VTS 后选择当前模型的热键，写入所选目标、保存规则，确认无误再允许本次会话触发。按住型只支持已有表情切换热键。停用后请检查状态提示，断线时可能需要手动恢复。
- **身体和呼吸**需要扩展或仅自定义模式，在 VTS 手动将 LLFBodyX/Y/Z 分别绑定到 ParamBodyAngleX/Y/Z，范围 ±10°，将 LLFBreath 绑定到 ParamBreath，范围 0–1。模型 ID 以实际读数为准。
- **录制库**在手机传入有效帧后才可开始，文件保存在 data/recordings。仅保存原始动作，分享前确认可公开。结束后等写盘完成。断电遗留的 .part 可尝试恢复到新文件。
- **对比**先保存 A 快照，修改设置后点“当前为 B · 重算”。回放先停止手机连接。要驱动模型，加载片段后连接 VTS、等模型档案应用、重算、播放，再选择 A 或 B 并点击发送。回放不触发真实热键。退出先停止连接、关闭片段，再重新开始手机连接。

保持本目录的 Python 模块、tests 和 docs 在一起。仍用原来的启动面捕.bat。启动后默认兼容模式，不自动创建扩展参数。

1. 点击开始连接，在“实时与诊断”看手机原始值与短时峰值。即使 VTS 正在等待授权也可以检查手机。帧龄只计算本机接收到发送的时间。repeat、backward、gap 分别表示重复内容、时间码倒退和序号跳跃次数，不能换算为丢包率。
2. 在“校准”页先采集自然表情，再按需闭眼、睁大眼、张嘴、微笑、鼓腮、吐舌。每项保持两秒，最后确认保存。个人校准按手机方向分开。快速校准仍可用。
3. 在“滤波”选择低延迟预设后点应用。分组留空跟随原来的平滑设置，One Euro 仅替换头部和视线滤波。若 VTS 本身又做平滑，请对照调整。
4. **先等顶部显示模型名**，再到“模型与测试”选扩展模式，选择通道并应用。首次遇到新模型使用兼容模式。仅自定义会停止发送原有默认输入。已创建的输入会保留在 VTS，取消勾选只停止发送。
5. 在 VTS 模型设置将输入绑定到模型实际输出。桥接器的“绑定备注”只作记录。默认 TongueOut 使用校准、增益和平滑，LLFTongueOut 是原始伸出量，LLFExprTongue 是处理后的自定义输入。一个输出选一个来源。五元音是口型估计。
6. 在“模型与测试”先本地预览，再按需发送一秒动作。嘟嘴要先启用 MouthPucker 或 ExprRound。模型输出通过“实时与诊断 → 读取模型输出”手动取样。收到注入回复不保证模型已绑定。

升级按 profiles.v2.json、profiles.v1.json、settings.json 的顺序读取。首次保存写 v2，保留旧文件，后续保存前备份为 profiles.v2.bak。档案无效时停止覆盖。退出后单独保留损坏文件，再从备份复制还原。回退到 0.5.0 时使用旧版源码和保留的 v1。令牌仍单独保存在 tokens.json。默认导出排除个人校准、来源 IP 与热键目标，仍含模型 ID 和非路径备注。

详见[开发规格](docs/development-0.5.md)、[通道表](docs/arkit-v6.csv)和[验收记录](docs/validation-0.5.md)。

## 面捕调节

「实时数值与调节」右侧有五项灵敏度，调整后立即生效：

| 选项 | 默认 | 作用 |
| --- | --- | --- |
| 眨眼灵敏度 | 1.2× | 调闭眼和单眼眨眼，数值越大越容易闭合，两种动作共用这一项 |
| 睁眼灵敏度 | 1.0× | 放大或缩小眼睛睁开幅度，数值越大越容易打开；低于 1× 会缩小最大睁眼幅度 |
| 张嘴灵敏度 | 1.5× | 调嘴巴开合幅度 |
| 笑容灵敏度 | 1.0× | 调嘴角和笑眼幅度 |
| 眉毛灵敏度 | 1.0× | 调挑眉与皱眉幅度，保留正常眉毛基准 |

头部幅度、视线幅度、整体平滑、开合平滑和反向开关也在同一区域。使用右侧滚动条或把鼠标放在调节区滚动，查看下面的选项。灵敏度使用倍率表示，计算针对 ARKit 系数，不对应 VTS 摄像头的 0–100 数字。

**同步眨眼**有三种模式：

- **从不**：两眼分别处理，保留单眼眨眼，作为默认模式。
- **总是**：两眼使用平均开合值。
- **当面部转动时**：校准后的左右侧转达到 15° 时，采用较睁开的眼睛联动两眼，减少遮挡导致的误闭眼；回到正面后恢复分别处理。判断使用补偿手机方向后的实际角度，不受头部幅度和反向开关影响。

**面捕丢失后**可选「保持动作」或「回到待机状态」。这里以 **超过 1 秒没有手机有效数据**判断丢失；ARKit v6 UDP 没有人脸存在标志，手机仍发送数据时不能可靠判断人脸是否离开画面。「保持动作」继续发送最后一帧，界面明确提示数据中断；默认「回到待机状态」释放输入，由 VTS 的模型待机设置接管。点击「停止」始终释放参数控制。

VTS 的「自动模式 A / 手动模式 B」是电脑摄像头的计算算法，手机 ARKit 输入不使用这套算法。本工具显示实际输入来源，并提供上述手动调节。[VTS 官方设置说明](https://github.com/DenchiSoft/VTubeStudio/wiki/VTube-Studio-Settings)

## 保存设置与恢复默认

窗口右下角有 **保存设置** 和 **恢复默认** 两个按钮：

- **保存设置**：立即保存当前幅度、平滑、方向、连接参数与校准。窗口底部显示「设置已保存」，重开程序后继续使用。
- **恢复默认**：将灵敏度、幅度、平滑、反向/左右眼交换开关、同步眨眼与丢失后状态恢复默认并保存；保留连接端口、帧率、手机方向与校准，连接期间也能使用。

滑块调整后仍会自动保存，正常关闭程序时也会读取并保存当前界面的设置。保存失败会在窗口底部和日志中提示；点击保存按钮失败时还会显示具体错误。恢复默认后，整体平滑是 `100 ms`，开合平滑是 `8 ms`。

## 平滑调节

在 **实时数值与调节 → 动作响应** 中调整两个滑块，连接期间立即生效并自动保存。数值越大越平滑，越小响应越快；设为 `0 ms` 关闭对应平滑。

| 滑块 | 默认值 | 范围 | 作用 |
| --- | --- | --- | --- |
| 整体平滑 | 100 ms | 0–250 ms | 头部、视线等动作；嘴巴平滑最多 25 ms，保留嘴型响应 |
| 开合平滑 | 8 ms | 0–120 ms | 同时控制睁眼、闭眼和眨眼，不随整体平滑变化 |

如果头部或视线抖动，可以提高整体平滑；如果眼皮抖动，可以提高开合平滑。数值过大时动作会跟得更慢。升级时保留原有的平滑设置，旧设置没有开合平滑值时使用 `8 ms`。

## 横放手机（旧版横屏面捕适配）

1. 把手机横着放，保持 ARKit / LIVE 发送开启。
2. 在工具「动作响应 → 手机方向」中，按**面向手机屏幕时**的前置镜头位置选择：镜头在左选「横屏 · 镜头在左」，镜头在右选「横屏 · 镜头在右」。镜头朝下时选「倒置竖屏」。
3. 手机摆好、自然睁开双眼并目视正中后，点击「校准」，再试左右转头、抬头低头和歪头。

方向补偿将头部左右/上下转动轴转换为人物的方向，并处理倒置时倾斜角度跨越边界的问题。眨眼、嘴巴和眼球视线系数保持按脸部方向处理，视线与眼睛开合校准照常生效。选项可以在连接期间修改，会保存到本地设置；改变方向后应重新校准。

如果手机发送的数据方向本身已正确，保持「竖屏 / 不补偿」。本工具使用手动选择，不根据手机界面是否旋转来自动切换方向。

## 已有功能

- 实时数值、连接状态、收发帧率与连接日志。
- 头部三轴旋转、左右眼开合、左右眼视线、张嘴、微笑、嘴巴左右、眉毛、鼓腮和舌头输入。
- 头部、视线与眼睛开合校准、整体与眨眼独立平滑、嘴巴/眨眼/视线幅度、头部各轴反向、左右眼交换。
- VTS 断线重连；授权保存；授权拒绝后不会反复弹出授权请求。
- 手机超过一秒没有有效帧时，可选择保持最后动作或释放参数控制进入待机。
- 模拟动作模式，可先测试 VTS 和模型映射。模拟数据会明确标出来源，重开程序默认关闭。

兼容模式使用 VTS 已有的默认输入参数。只发送 VTS 实际返回的参数，并按它的取值范围裁剪；没有创建专用 VBridger 参数。模型最终能表现什么动作，取决于模型本身的绑定。

## 排查

| 现象 | 检查 |
| --- | --- |
| 等待手机数据 | IP/端口、同一局域网、LIVE 发送、ARKit 模式、iOS 设置中的本地网络权限 |
| 已收到手机数据，但无法解析 | 数据已到达电脑；查看具体错误，首先确认 Capture Mode 为 Live Link（ARKit） |
| UDP 11111 无法使用 | 可能被 Unreal Engine 占用；工具与手机都改为 `11112` |
| 防火墙阻止接收 | Windows 提示时允许此应用接收私人网络的数据；只放行选用的 UDP 端口 |
| VTS 未连通 | 开启插件 API，确认端口；无需开启 VTS 自带摄像头面捕 |
| 授权被拒绝/撤销 | 点停止，再开始，在 VTS 中允许插件 |
| 数值在动，模型不动 | 在模型设置中检查 FaceAngleX/Y/Z、EyeOpenLeft/Right、MouthOpen 等输入映射；关闭其他正在覆盖相同参数的插件 |
| 头部方向或幅度不对 | 在调节页调整幅度与反向；实际头部单位及正负方向需要手机实测确认 |
| 眼睛嘴巴数值在动，头部三轴一直为 0 | 手机开启 Stream Head Rotation 后再转头测试 |
| 平视时眼球偏向一边 | 自然睁眼、目视希望作为正中的位置，点击「校准」；移动手机后可以重新校准 |
| 正常睁眼时模型像半闭着眼 | 自然睁开双眼后点击「校准」，再根据模型调整「睁眼灵敏度」与「眨眼灵敏度」 |
| 横放手机后转头变成点头，或人物一直歪着 | 在「手机方向」选择镜头在左/在右，再点击「校准」 |

设置：工具目录下的 `data/profiles.v2.json`。授权：同目录的 `tokens.json`。默认目录按源码位置确定，从其他目录启动也使用同一位置。它们保存在电脑本地，程序不上传面捕数据；WebSocket 只连接 `127.0.0.1`，UDP 从局域网接收。

## 协议来源与限制

- [Epic：iOS 面捕设置、网络目标与头部旋转](https://dev.epicgames.com/documentation/en-us/unreal-engine/recording-face-animation-on-ios-device-in-unreal-engine)
- [Epic 官方 App Store 页面：Live Link（ARKit）捕捉模式](https://apps.apple.com/us/app/live-link-face/id1495370836)
- [GodotARKit 原作者的 ARKit v6 解包实现](https://github.com/Jules-NC/GodotARKit/blob/main/arkit_packet.gd)
- [PyLiveLinkFace 原作者的编码实现与通道顺序](https://github.com/JimWest/PyLiveLinkFace/blob/main/pylivelinkface/pylivelinkface.py)
- [VTS：授权](https://github.com/DenchiSoft/VTubeStudio#authentication)、[默认输入查询](https://github.com/DenchiSoft/VTubeStudio#requesting-list-of-available-tracking-parameters)、[参数注入](https://github.com/DenchiSoft/VTubeStudio#feeding-in-data-for-default-or-custom-parameters)
- [websockets 16.0：同步客户端](https://websockets.readthedocs.io/en/16.0/reference/sync/client.html)

v6 数据格式按公开参考实现独立编写；Epic 的上述用户文档并未直接公布二进制帧结构。PyLiveLinkFace 的旧版头部编码与标准 v6 帧在字节上兼容，测试覆盖两种独立构造方式。默认将 headYaw/headPitch/headRoll 按弧度转换为角度，这个比例和轴正负需要真机校准。

本版仅支持 **Live Link（ARKit）v6，61 通道**，不支持 **MetaHuman Animator** 模式。没有修改 VTS 水印或收费功能。此工具自行接收外部面捕数据，再调用公开 API。

以下为原版实测记录，不代表 0.8.0 已完成真机验收。原版已用本机 iPhone 实测 ARKit UDP 接收与真实 VTS 参数注入：手机约 60 帧/秒，眨眼、嘴巴和头部三轴数值随动作变化。开启 Stream Head Rotation 后，实测左右、上下和倾斜都有变化。51 项自动测试覆盖协议、状态提示、授权、参数注入、头部/视线/眼睛开合校准、五项灵敏度、同步眨眼、横屏方向补偿、独立开合平滑、不同帧率下的平滑一致性、旧设置兼容和断流保持/释放。GUI 检查覆盖保存、恢复默认、保存失败提示、滚动与重开后设置保留。具体模型的动作映射仍需按模型本身的绑定确认。

横屏「镜头在左」已实测手机数据接收与校准，校准后倾斜数值不再因横放手机而持续达到上限。「镜头在右」与倒置摆放的方向转换由自动测试验证。

## 开发与自检

Python 3.11，Tk 8.6，websockets 16.0。依赖在项目内 `.venv` 安装。

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

BAT 入口也支持自检：

```bat
启动面捕.bat --self-test --report source-self-test.json
启动面捕.bat --smoke-test --settings-dir test-results\smoke --report source-gui-test.json
```

自检会临时创建本机随机端口的模拟 UDP / WebSocket 服务，不连接真实 VTS，不需要手机。支持 `--smoke-test --report gui-test.json` 检查 GUI 创建。`--settings-dir` 可指定独立设置目录。

## 贡献与许可证

欢迎提交 [Issue](https://github.com/1Cyril279/LiveLinkFace-VTS/issues) 或 Pull Request。报告连接问题时，请注明 Windows / Python / Live Link Face / VTS 的版本、捕捉模式和界面中的错误提示。请勿提交 `data/tokens.json`、个人配置或真实手机数据包。

本项目使用 [MIT 许可证](LICENSE)。第三方组件和协议参考见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。这是独立社区工具，未与 Epic Games、VTube Studio 或 Live2D 官方建立关联。
