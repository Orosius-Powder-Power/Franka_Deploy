# FR3 工位配置

在项目根目录使用 `from station_config import camera, robot`。同一台 FR3 上的各模型共用物理标定。导入模块不会连接机械臂、相机或模型服务。单独处理腕图时只需导入 `camera`。

## 腕相机

从 USB 原图确认夹爪在哪一侧，并传入原图的宽、高。若后续做了整图等比缩放或旋转，另传实际处理参数。下例假定夹爪在原图上方。

```python
from station_config import camera

raw = camera.wrist_intrinsics(gripper_at='top', size_wh=(1280, 720))
view = camera.wrist_intrinsics(gripper_at='top', size_wh=(1280, 720),
                               output_size_wh=(640, 360), rotate_180=True)
u, v = raw.project(0.4, -0.1, 1.0)
u_view, v_view = view.project(-0.4, 0.1, 1.0)
```

| 使用位置 | 输出尺寸 | `rotate_180` |
| --- | --- | --- |
| 当前 USB 腕部原图 | 保留原尺寸 | `False` |
| Poke 单臂 PNG | 640 × 360 | `False` |
| Awomo 右腕 JPEG | 640 × 360 | 本次会话的 `rotate_wrist`，默认 `True` |

接口只计算几何关系，不修改图像或模型请求。主点按像素中心换算。旋转后光学坐标 X、Y 反号，Z 不变。若已按输出方向选过内参，勿重复旋转。裁切、补边、其他增稳模式或新镜头需要另行核对。详见[标定条件和误差](../docs/poke-fr3-calibration/README.md)。

## 腕部手眼外参

`camera.wrist_extrinsics(gripper_at='top', rotate_180=True)` 使用与内参相同的原图方向和旋转选项，返回把相机坐标变到法兰坐标的 4 × 4 矩阵。等比缩放不改变相机坐标轴。求基座下的相机位姿时使用曝光时刻的 `base_T_flange @ flange_T_camera`。

正式标定和粗标参考各自使用独立的本机文件。两者均由所有模型共享，缺少所选文件时抛出 `FileNotFoundError`。传入 `path` 可以更换文件路径，仍会检查用途。请勿用相机对棋盘的单帧位姿或单位阵占位。

| `source` | 本机文件（相对项目根目录） | 用途 |
| --- | --- | --- |
| `'calibrated'`（默认） | `.config/wrist-hand-eye.json` | 正式外参。不会自动读取粗标文件 |
| `'reference'` | `.config/wrist-hand-eye-reference.json` | 仅供离线对照。读取会发出 `RuntimeWarning`，请勿用于真机运动 |

例如，采集时 USB 原图里夹爪从下方伸入，离线分析未旋转的原图时可用以下代码。若程序对这张原图旋转了 180°，向内外参接口同时传入 `rotate_180=True`。

```python
from station_config import camera

flange_T_camera = camera.wrist_extrinsics(gripper_at='bottom', source='reference')
```

| 文件字段 | 含义 |
| --- | --- |
| `intrinsics_id` | 必须与 `camera.WRIST_CALIBRATION_ID` 一致 |
| `gripper_at` | 求解该矩阵时所用的相机坐标方向，取 `top` 或 `bottom` |
| `flange_T_camera_m` | 四行四列的刚体变换，平移以米计。使用手眼求解器时先确认输入的末端位姿采用法兰系 |
| `status`、`active`、`motion_qualified` | 粗标必须显式写入 `"rough"`、`false`、`false`。正式文件使用 `"calibrated"`、`true`、`true`。兼容三项均缺省的旧版正式文件，拒绝部分填写 |

支架加固、重装或相机相对法兰发生位移后，旧粗标仅用于复盘旧数据。重新采集、求解并通过独立验证后另存正式文件，勿直接修改粗标标记。加载器检查内参版本、坐标方向和刚体矩阵，无法检测支架是否松动。

## 前后相机

`camera.factory_intrinsics('front', size_wh=(1280, 720))` 按本机相机服务的设备绑定读取前视彩色内参。后视使用 `'rear'`，深度通道使用 `stream='depth'` 和对应原始尺寸。保留各 SDK 的畸变定义。只读同级相机项目里的 `camera-sources.json` 和 `calibration/factory-intrinsics.json`，未采用纸板测出的临时外参。

## FR3、夹爪与任务坐标

| 入口 | 来源与用途 |
| --- | --- |
| `robot.HOME_JOINTS`、`robot.JOINT_TOLERANCE_RAD` | 直接复用控制中心 `franka_control.reset` 的七轴实验 Home 和验收容差，单位 rad。回程轨迹仍由原复位程序执行 |
| `robot.GRIPPER_OPENING_M` | 工位 Robotiq 2F-85 的标称全开行程，单位 m |
| `robot.load_config()` | 读取 `FRANKA_CONFIG`，缺省为同级 `roboapi/config.yaml` |
| `robot.load_task_profile(cfg)` | 读取当前设备配套的 RoboAPI 任务标定并校验安装身份。通过 `profile.home_native_pose7`、`profile.plane_native_poses7` 和 `profile.adapter()` 获取笛卡尔 Home、触台点和坐标变换 |
| `robot.load_workcell_bounds()` | 读取可选的 `FRANKA_WORKCELL` 法兰范围，未配置时返回 `None`。原有任务空间和动作检查继续生效 |

新增模型沿用工作台提供的观测和坐标变换。模型自己的历史帧、输入尺寸、归一化、凭据和虚拟机构参数留在各自适配目录。Awomo 的 `PIPER_HOME` 是映射所需的虚拟六轴参考姿态，与真实 FR3 的七轴复位位置分开维护。
