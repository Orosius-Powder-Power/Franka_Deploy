训推平台网址：https://180.76.50.94:18082/

第一次 API 调用
在自己的电脑或应用服务器上调用公网 HTTPS API，依次查询可用模型、查看输入要求并提交推理请求。

获取 API Key
首次使用可在 登录页 注册账号，验证邮箱后即可登录。

登录平台后，在 API 密钥 创建个人密钥。密钥有效期为 30 天，创建时请保存显示的完整 Key。

在 Bash 中设置公网基础地址，保留端口 18082。

export PLATFORM_URL='https://180.76.50.94:18082'复制
单独执行下面一行。看到 API Key 提示后粘贴密钥并按回车，输入时终端不会回显。

IFS= read -r -s -p 'API Key: ' PLATFORM_API_KEY; printf '\n'复制
查询模型与 schema
在 Authorization 请求头发送个人 API Key。 GET /v1/models 返回可用模型，从 data[].id 读取模型 ID。

printf 'Authorization: Bearer %s\n' "$PLATFORM_API_KEY" |
  curl --fail-with-body -sS --connect-timeout 5 --max-time 15 \
    -H @- "$PLATFORM_URL/v1/models"复制
从响应中选择模型 ID。下面以 awomo0.5-piper-digua 为例，先读取 schema，再准备输入。

PLATFORM_MODEL='awomo0.5-piper-digua'
printf 'Authorization: Bearer %s\n' "$PLATFORM_API_KEY" |
  curl --fail-with-body -sS --connect-timeout 5 --max-time 15 \
    -H @- "$PLATFORM_URL/v1/models/$PLATFORM_MODEL/schema"复制
提交推理请求
运行 T0034 离线样例
登录后下载样例包。其中的 payload.json 包含历史和当前两组三路图像、物理状态和指令，可以直接提交。运行前请确认模型列表中有 T0034 EMA。

下载 T0034 离线样例
仅下载 Python 脚本
在保存压缩包的目录解压并提交请求，响应写入 api-result.json。

unzip ap342-t0034-shared-q-ema120000-sample.zip -d t0034-sample
cd t0034-sample
printf 'Authorization: Bearer %s\n' "$PLATFORM_API_KEY" |
  curl --fail-with-body -sS --connect-timeout 5 --max-time 180 \
    -H @- -H 'Content-Type: application/json' \
    --data-binary @payload.json --output api-result.json \
    "$PLATFORM_URL/v1/infer"复制
使用 Python 样例
在解压目录中运行脚本。它会查询模型和 schema、编码图像并提交推理。按提示输入 Key，也可以通过 PLATFORM_API_KEY 环境变量传入。结果写入 results/api-result.json。

python -m pip install httpx
python api_quickstart.py --model ap342-t0034-shared-q-ema120000 \
  --history sample/history \
  --instruction "Put the green apple into the black basket with the right gripper."复制
样例使用录制图像和历史参考状态，用于验证 API 调用。模型 API 只返回预测数据。

运行 awomo0.5-piper-digua
此模型复用 T0034 的录制样例。样例包和 Python 脚本都已将这六个采集时间设为离线推理的默认值。

下载 awomo0.5-piper-digua 样例
unzip awomo0.5-piper-digua-sample.zip -d piper-digua-sample
cd piper-digua-sample
printf 'Authorization: Bearer %s\n' "$PLATFORM_API_KEY" |
  curl --fail-with-body -sS --connect-timeout 5 --max-time 180 \
    -H @- -H 'Content-Type: application/json' \
    --data-binary @payload.json --output api-result.json \
    "$PLATFORM_URL/v1/infer"复制
在解压目录运行 Python 脚本。脚本会编码图像并自动发送默认时间戳。

python -m pip install httpx
python api_quickstart.py --model awomo0.5-piper-digua \
  --history sample/history \
  --instruction "Put the green apple into the black basket with the right gripper."复制
POST /v1/infer 输入说明
将观测数据作为 JSON 提交，设置 Content-Type: application/json。契约 ID、图像尺寸和时间要求以所选模型的 schema 为准。

awomo0.5-piper-digua 请求示例
示例包含历史和当前两组三路图像及其采集时间、14 维 state 和任务指令。实际调用时，用对应图像的完整 base64 内容替换每处 ...。也可直接提交 离线样例 中的完整 payload.json。

离线调用时，直接照传下方的六个默认时间戳即可。历史图像仍取自当前图像约 1.6 秒前。

{
  "model": "awomo0.5-piper-digua",
  "input_contract": "ap342-t0034-shared-q-history2-v1",
  "image_layout": "views",
  "preprocessing": "raw_views_v1",
  "image_groups": [
    {
      "role": "history",
      "images": {
        "front": "data:image/jpeg;base64,...",
        "left_wrist": "data:image/jpeg;base64,...",
        "right_wrist": "data:image/jpeg;base64,..."
      },
      "timestamps": {
        "front": 1794453331.5277162,
        "left_wrist": 1794453331.5405555,
        "right_wrist": 1794453331.5146391
      }
    },
    {
      "role": "current",
      "images": {
        "front": "data:image/jpeg;base64,...",
        "left_wrist": "data:image/jpeg;base64,...",
        "right_wrist": "data:image/jpeg;base64,..."
      },
      "timestamps": {
        "front": 1794453333.1288772,
        "left_wrist": 1794453333.1417122,
        "right_wrist": 1794453333.115798
      }
    }
  ],
  "instruction": "Put the green apple into the black basket with the right gripper.",
  "state": [
    0.063079, 0.6624, -0.506761, -0.274052, 0.169298, 0.266656, 0,
    0.650713, 0.770102, -0.81183, 0.104353, 0.42165, -0.258841, 0.0027
  ],
  "observation_id": "offline-ui-reference-20261112",
  "include_model_image": true,
  "include_prediction_image": true
}复制
使用自己的观测
JSON 字段	填写方式
model / input_contract	model 填写 GET /v1/models 返回的模型 ID，input_contract 填写该模型 schema 中的 input_contract.id。更换模型时重新读取 schema。
image_layout / preprocessing	本示例使用 views 和 raw_views_v1。三路图像分别传入，由服务端完成模型前处理。
image_groups	T0034 和 T0065 按 history、current 的顺序提交。历史组取自当前观测约 1.6 秒前。每组的 images 包含 front、left_wrist、right_wrist 三路 PNG 或 JPEG 的 base64 data URL。
state	填写与当前观测对应的 14 个有限物理数值，依次为左臂 6 个关节、左夹爪、右臂 6 个关节、右夹爪。关节单位 rad，夹爪开口单位 m。例如 state[0] 是左臂 J1 的角度，state[6] 是左夹爪的开口。
instruction	与观测场景匹配的非空任务指令。
observation_id / include_model_image	可选。observation_id 用于关联本次观测与返回结果。include_model_image 设为 true 可获取前处理后的模型输入预览。
image_groups[].timestamps	awomo0.5-piper-digua 每组都需附带此字段，单位为秒。离线推理可直接使用上方请求示例中的默认值。本地 T0034 和 T0065 可省略此字段。
接口路径、返回字段和错误说明见 API 参考。

API 输出说明
POST /v1/infer 返回 JSON 格式的预测结果。核心字段 output 包含关节目标和夹爪开口。T0034 和 T0065 的输出形状均为 24 × 14。

响应示例
下面用 awomo0.5-piper-digua 展示响应结构。数值仅作示意，24 行 output 只展示前两行，图像数据已省略。完整响应见 curl 保存的 api-result.json 或 Python 保存的 results/api-result.json。

{
  "id": "req_example",
  "model": "awomo0.5-piper-digua",
  "output": [
    [0.06, 0.66, -0.51, -0.27, 0.17, 0.27, 0.0, 0.67, 0.83, -0.84, 0.11, 0.42, -0.27, 0.0014],
    [0.06, 0.66, -0.51, -0.27, 0.17, 0.27, 0.0, 0.66, 0.88, -0.83, 0.09, 0.38, -0.27, 0.0018]
  ],
  "metadata": {
    "action_shape": [24, 14],
    "action_schema": "piper_dual_joint14_absolute_v1",
    "joint_unit": "rad",
    "gripper_unit": "m",
    "model_action_hz": 15,
    "observation_id": "offline-ui-reference-20261112"
  },
  "model_image": "data:image/png;base64,...",
  "prediction_image": "data:image/jpeg;base64,..."
}复制
如何解读 24 × 14 动作数组
24 行表示连续的时间步。动作序列的采样频率为 15 Hz，相邻两行间隔约 66.7 毫秒，按该频率使用一段 24 步约覆盖 1.6 秒。每一行包含同一时刻双臂和夹爪的目标值。

列索引（从 0 开始）	目标	单位
0–5	左臂 J1–J6 的绝对目标角度	rad
6	左夹爪目标开口	m
7–12	右臂 J1–J6 的绝对目标角度	rad
13	右夹爪目标开口	m
output[0][0] 是第一个时间步的左臂 J1 目标角度， output[0][6] 是同一步的左夹爪开口。0.5 rad 约为 28.6°，0.02 m 表示 2 厘米开口。API 已完成动作解码与反归一化，可以直接按上述单位读取绝对目标值。

响应字段说明
字段	说明
id / model	本次推理结果的标识，以及实际返回结果的模型 ID。
output	动作数组，每行对应一个时间步，各列含义见上表。
metadata.action_shape / action_schema	动作数组形状与动作格式标识，用于检查格式兼容性。
metadata.joint_unit / gripper_unit / model_action_hz	关节单位、夹爪开口单位和动作序列的采样频率。
metadata.observation_id	回传请求提供的观测 ID，用于关联原始输入。
metadata.deployment_revision / seed / trace	模型部署版本、采样种子和输入处理信息，用于排查和复现。
metadata.timing_ms	模型服务内记录的各阶段耗时，单位毫秒。具体项目随模型和请求的输出而定。
model_image	请求 include_model_image=true 时返回的模型输入预览，格式为 base64 data URL。
prediction_image / metadata.prediction_image	对支持未来图像的模型，可请求 include_prediction_image=true。成功解码时返回预测图，并将状态标为 ready。offset_seconds 表示预测画面相对当前观测的时间偏移。T0034 的偏移为 1.6 秒，解码失败时状态为 error。
使用结果前，核对模型 ID、观测 ID、数组形状，并确认所有数值有限。若缺少预测图，可分别检查图像状态和动作数组。

在推理工作台查看图像与曲线
常见问题
连接超时或 curl 显示 HTTP 000
API 返回 HTTP 401
推理接口返回 HTTP 422
其他状态和请求编号的用法见 API 参考。