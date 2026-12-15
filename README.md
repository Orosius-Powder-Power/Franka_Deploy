# FR3 真机测试台

在控制主机打开 [测试台](http://127.0.0.1:8765)。从自己的电脑访问时，用已有的 SSH 主机配置转发同一端口。

```sh
ssh -N -L 127.0.0.1:8765:127.0.0.1:8765 franka
```

## 启动和运行

控制主机已注册用户服务，可用 `systemctl --user start fr3-workbench.service` 启动，用 `journalctl --user -u fr3-workbench.service -n 40` 查看最近的会话、逐轮实际派发数和结束状态。网站启动时处于空闲状态。服务停止时也可以在终端直接启动。

```sh
cd /home/franka/honghaoyang
/home/franka/roboapi/.venv/bin/python server.py
```

相机来自同机 8766 端口的 [三视角采集服务](../camera/README.md)。它按设备绑定识别 DJI、Orbbec、D455，读出的 JPEG 带主机单调时钟时间戳。浏览器显示三路实时画面。画面标签的毫秒数表示从采集到服务发出 JPEG 的帧龄。腕部离线时，开始测试按钮暂停使用。腕部 DJI 需开启 Webcam 模式。

如果报 Robotiq 未激活，现场核实夹爪空载、指间和完整开合行程无人接触后，执行 `/home/franka/roboapi/.venv/bin/python activate_gripper.py --clearance-confirmed`。已激活时只读取状态。

在网页选择模型，输入中英文指令，设置轮数，点击「开始测试」。使用语音时，选择语言并允许浏览器使用麦克风。每次录一句，输入框下方实时预览。停顿或点击「结束录音」后，网页将最终结果追加一次。要替换旧指令，请先清空输入框。录音期间不能启动测试，录音结束后请核对文字再提交。

默认「仅推理」读取真实状态、请求模型并显示动作，不派发运动。「真机执行」逐行执行通过整批检查的动作。页面分别显示本轮已派发步数、通过反馈验收的步数以及法兰相对本轮观测起点的净位移。已派发的末步可能尚未到位。运动中断后尝试重新读取状态，读不到新数据时显示位移未知，不自动重试。运行中保持操作页打开，可点击「停止任务」。真机运动丢失腕部帧或页面心跳会请求停止。

测试控制区显示 Desk 状态、已解锁轴数和 FCI。出现 td2Timeout 时，按 Desk 提示完成安全自检。返回 Home 时，先结束进行中的任务，确认 Desk 已解锁七轴、启用 FCI，且当前位置到 Home 的整段关节回程有净空，再点击「回 Home」。本站复用 [实验七轴 Home 和低速轨迹](../franka-control-center/src/franka_control/reset.py)。确认后起点偏移大于 0.01 rad 时重新核对。已在 Home 容差内时直接验收。返回后用至少半秒的 FCI 实测数据核对最大角误差 0.003 rad 和最大关节速度 0.01 rad/s。直接关节回程没有环境避障能力；有接触、线缆缠绕或回程被遮挡时，需在现场先解除约束。

## 工位与模型配置

所有模型通过 `from station_config import camera, robot` 读取同一工位。新增模型时，直接复用[工位配置接口](station_config/README.md)，只在平台目录维护各自的请求协议、图像处理、模型参数和凭据。

| 共享配置 | 入口 |
| --- | --- |
| 相机服务、腕相机内参、腕部手眼外参、前后相机出厂内参 | [camera.py](station_config/camera.py) · [手眼外参与离线粗标参考](station_config/README.md#腕部手眼外参) · [腕相机标定与验证](docs/poke-fr3-calibration/README.md) |
| FR3 七轴 Home、复位容差、夹爪行程、RoboAPI 任务标定和工位范围 | [robot.py](station_config/robot.py) |

| 平台 | 配置 | 适配代码 | 接口资料 |
| --- | --- | --- | --- |
| Awomo | [config.py](Awomo/config.py) 包含接口地址、模型、视角、时间间隔和归一化统计 | [接口与采样](Awomo/provider.py)、[单臂占位](Awomo/single.py)、[PiPER 映射](Awomo/piper_bridge.py)、[密钥设置](Awomo/setup_awomo.py) | [Awomo_API](Awomo/Awomo_API/API.md) |
| Poke | [config.py](Poke/config.py) 包含官方端点、DNS 设置和密钥路径 | [接口与会话](Poke/provider.py) | [Poke RoboAPI](Poke/Poke%20RoboAPI.md) |

[server.py](server.py) 注册两个平台，共用接口在 [model_provider.py](model_provider.py)。运行入口、模型 ID 和网页选择项保持不变。请将密钥保留在服务端环境变量或受限文件中，勿写入平台源码或示例。

## 模型与控制约定

- Awomo 的 T0034、T0065 和 awomo0.5-piper-digua 使用独立凭据。在 Windows PowerShell 运行 `ssh -t franka python3 /home/franka/honghaoyang/Awomo/setup_awomo.py`，按提示粘贴密钥。默认保存至控制机 `~/.config/fr3-workbench/awomo.key`，也可由服务端指定 `AWOMO_TOKEN_FILE` 或 `AWOMO_API_KEY`。
- Awomo 的三项部署使用双臂 Piper 接口。本站用虚拟右臂表示单臂 FR3，丢弃左臂动作。初次验证请选择「仅推理」和一轮，在指令中指定右夹爪，例如「用右夹爪把柠檬放进碗里」。先核对模型预览的方向、两臂各自的变化量及 FR3 目标，跨本体抓取成功率尚未验证。
- 以实验 FR3 Home 对应虚拟 Piper 右臂关节 `[0, 1.6, -0.95, 0, 1, 0]` rad 为参考，假设基座轴平行，在法兰中心对齐位置和朝向。每轮用实测 FR3 位姿求 Piper 逆解，将右臂绝对关节目标经正运动学转换到标定任务系。采用 [AgileX 默认偏置参数](https://github.com/agilexrobotics/piper_sdk/blob/master/piper_sdk/kinematics/piper_fk.py) 和 [关节范围](https://github.com/agilexrobotics/piper_ros/blob/noetic/src/piper_description/urdf/piper_description.urdf)。这是一套实验映射，尚需核对实际夹具、指尖与相机坐标。夹爪按 2F-85 的 85 mm 行程换算，85–100 mm 的有效目标按全开处理并记录。网页可切换 24×14 原始动作与 24×8 FR3 目标。模型标称 15 Hz，真机沿用下述逐点验收节奏。
- PokeBot 从账号的模型列表读取每个模型的 schema，界面只列出兼容的单臂模型。凭据由服务端读取，支持 PLATFORM_API_KEY 或 PLATFORM_TOKEN_FILE。指定文件优先于自动查找。本工位也支持项目的 .config/roboapi/dual-model.key 和同账号已有的 roboapi/model-api-key。
- 当前 PokeBot 单臂工位每轮发送指令、同期腕部 RGB PNG 和实测的八维状态。图像等比缩小，最长边至多 640 像素。状态依次是标定任务坐标下的法兰 XYZ（米）、xyzw 四元数、Robotiq 的归一化开度。模型返回的每行同样是绝对目标。输入帧、动作、已派发步数与预测图分别展示。预测图取决于响应是否提供相应字段。[官方观测协议](https://developers.pokebot.com/zh/docs/roboapi/latest/inputs.md)
- 同一任务复用一个会话。每轮在静止观测时比对两个不同采集时间的腕部帧。缩略图任一 RGB 通道的平均绝对变化超过 8/255 时重新取帧，持续 1.6 秒无法取得稳定画面则中止。取得新观测后再请求动作，下一轮或关闭时携带原 assistant 消息和执行回执。超时不重放历史动作。「仅推理」报告零步。[连续任务与会话](https://developers.pokebot.com/zh/docs/roboapi/latest/model-contract.md)
- franka_infra 的 FastWAM 示例使用七维增量。本站使用其单步约束和控制主机上的 franky，通过控制中心的同一原生连接执行标定变换后的绝对目标。每个目标由原生 CartesianWaypointMotion 执行。短行程按起始指令坐标系内的平移和转角分量降低速度上限，按 180 ms 节奏估算，保持原有全局速度、加速度和加加速度上限。到点保持 100 ms，极小位移或纯夹爪动作保持 280 ms。逐行校验新鲜的静止反馈、法兰误差和夹爪响应。这个调试模式不保证模型训练时的动作频率。
- Ruckig 报 `-111` 表示多轴时间同步计算失败。franky 2.0.0 在到位保持时清除 `minimum_time`，可能触发一次残余位移的重新规划，因此这里不指定该参数。发生规划错误时停止本轮，保留已派发和已验收的区别，不跳过或重放动作。服务日志中的 `planner_error` 记录派发前的指令位姿、速度、加速度、目标、限速和耗时，便于离线排查。
- `FRANKA_CONFIG` 可指定 RoboAPI 工位配置（默认同账号 `roboapi/config.yaml`）。实验七轴 Home 用于复位。模型执行不再以 Home 为中心限制累计位移，跨轮仍检查任务坐标范围和单步位姿变化。可用 `FRANKA_WORKCELL` 指定额外的 JSON 工位边界，`flange_min_m` 和 `flange_max_m` 是基座系 XYZ 米制下界和上界。
- 预览和真机执行都检查标定触台高度。把原工位三个触台姿态的法兰中心变换到任务坐标系，取最高的 Z 作为允许下界。整轮下发前检查起点和全部目标，执行中检查各步起点和反馈。此高度依赖标定时的工具、姿态和台面，不能保证倾斜夹爪、腕部相机、连杆和线缆的净空。更换工具或调整桌面后请重新核对标定。系统不自动避障，回 Home 前也要检查整段回程。
- 接入其他模型时，实现 [ModelProvider 和 PolicySession](model_provider.py)，给 provider 设置唯一 name，再通过 `server.py --provider my_module:create_provider` 加载。模型适配层负责将平台输出转换为上述绝对目标，或为新动作语义增加相应的硬件适配。执行层只使用标准化的观测和动作。

## 离线测试

[test/](test/) 集中存放 Python 单元测试、浏览器语音回调测试和单独运行的 Awomo 在线验收脚本。下列命令从项目根目录运行，只执行离线测试，无需真机或麦克风，也不消耗模型推理次数。

```sh
cd /home/franka/honghaoyang
/home/franka/roboapi/.venv/bin/python -m unittest discover -s test -t . -v
node test/test_speech.js
```

## PokeBot 返回网页 404 时

2026-12-11 核对发现，控制机在 11 月 5 日为 `api.pokebot.com` 添加的 hosts 记录指向 `124.223.51.93`。该地址当时返回 RoboAPI 文档网页，模型列表和模型 schema 都返回 HTML 404。官方 API 仍使用 [https://api.pokebot.com/v1](https://developers.pokebot.com/zh/docs/roboapi/latest/cloud-console.md)。

测试台仅在官方域名解析到这个旧地址时，向阿里公共 DNS 的 HTTPS 解析接口查询该域名的 A 记录，并按 DNS 有效期缓存结果。解析请求不携带密钥、图像、指令或状态。模型请求保留官方域名的 HTTP Host、TLS SNI 和证书校验。解析失败时停止当前请求，不自动重放推理。自定义平台地址、Awomo、系统 hosts 和全局代理均不受影响。其他直接使用系统解析的程序仍可能受旧记录影响。

## Awomo 单臂实验

单臂描述的是控制对象。AP342 的视觉输入另有三个固定槽位。默认仅上传右腕，前视和左腕填黑图。勾选「同时上传前视到 Awomo」才会把前视图像也发送到模型平台。启用前请核实相机视野、朝向和人员隐私。后视只在本地显示。前视缺帧或与腕部采集时差超过 100 ms 时不能用这对帧推理。切换视角设置会回到「仅推理」。

当前工位的夹爪从画面上方伸入，Piper 本地右腕样例（原始图像不随仓库发布）的指尖在下方。默认仅对发给 Awomo 的腕图旋转 180°，可取消以对照原方向。这个选择仍需手眼标定验证，未改动外部相机、PokeBot 或运动坐标系。每路图像独立编码为 640×360 JPEG。服务端拼图为 320×288，右腕在右下 160×96。「放大右腕」只改变网页显示。预测图表示模型时间 +1.6 秒。

第一轮采集两帧。多轮任务在内存保留最近 50 对以内的 JPEG，从第二轮开始优先使用当前时刻之前 1.6 秒的真实运动历史。实际间隔允许误差 120 ms，缓存不足时重新采样。运行记录显示实际间隔、是否重新采样、两臂最大单关节和夹爪开度变化。历史帧不跨任务复用，后续状态始终取当前反馈。

### 缺失左臂的处理

后训练源码取自 NeMo_Wan 的 `codex/real-ap344-history-vl-ema`，提交 `5a0d0a93`。在 `Automodel/nemo_automodel/components/datasets/diffusion/unified_robot/` 下，`bos_action_patch_history.py` 定义历史取帧，`bos_piper_dataset.py` 的 `_normalize` 在 q01/q99 归一化后将无效维度置零。`train_action_patch.py` 中的动作掩码用于计算损失。当前 HTTP 接口没有可传入的单臂或相机掩码，黑图也没有约定的屏蔽语义。

[左臂占位值](Awomo/single.py)取 Canonical80 的 0–5、16 槽，按 (q01 + q99) / 2 反推使模型状态接近零的物理值。第 16 槽是闭合度，按 (1 − 闭合度) × 0.1 换成米。真实右臂直接使用虚拟关节和实测开度。API 已返回绝对目标，客户端不再归一化或累加。占位不能消除双臂模型内部的左右臂耦合，也不表明训练覆盖了缺臂样本。

| 部署 | 输入占位依据 | 统计文件 SHA256 前缀 |
|---|---|---|
| T0034 | shared_qstats_20261110 | `d8a7a4b0` |
| T0065 | beiren_expanded_20261113 | `72f496bd` |
| awomo0.5-piper-digua | 暂用 T0034 中点，未取得部署统计原件 | `0907d4d8` |

两份已核实的源文件均位于上述提交的 `Automodel/docs/data_records/<目录>/training_normalization_q01_q99.json`。地瓜版与 T0034 的 EMA 权重哈希相同，三组合成状态逐组得到相同的输入张量哈希，但输出有差异。正式对比前需复核地瓜版独立统计。工作台检查模型、权重、统计和返回的观测编号，部署发生变化时会拒绝沿用旧适配。

### 无硬件验收

在本目录运行以下命令会用已配置的账号向三个接口各发送一次合成图片与虚拟状态，消耗平台推理次数。加 `--model T0065` 可只测一个。脚本不读取工位相机、不连接机械臂、不派发任何动作。

```sh
/home/franka/roboapi/.venv/bin/python -m test.check_awomo
```
