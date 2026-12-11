网址：https://pokebot.com/

> ## 文档索引
> 在此获取完整文档索引： https://developers.pokebot.com/zh/llms.txt?version=latest
> 请先使用此文件发现所有可用页面，再继续查阅具体内容。
API Key路径：honghaoyang/.config/roboapi/dual-model.key

# 账户与 API Key (/zh/docs/roboapi/latest/cloud-console.md)

在 [开发者控制台](https://platform.pokebot.com) 管理云端账户和调用凭据。使用创建的 API Key 连接正式模型 API：`https://api.pokebot.com/v1`。

## 创建 API Key [#创建-api-key]

1. 登录或注册账户。
2. 打开 API Key 管理，创建一个密钥。用机器人或应用名称命名，方便以后区分。
3. 检查该密钥可访问的模型与可用额度，然后将密钥保存到运行程序的电脑上。

不要把 API Key 写入公开代码或分享给其他用户。不同应用使用独立密钥；不再使用时，在控制台撤销。

## 配置调用地址 [#配置调用地址]

正式 **Base URL** 为 `https://api.pokebot.com/v1`，配置时保留末尾的 `/v1`。账户管理使用 `https://platform.pokebot.com`，API 请求使用前者。

设置调用地址，并输入你在开发者控制台创建的 API Key：

```bash
PLATFORM_BASE_URL="https://api.pokebot.com/v1"
read -r -s -p 'API Key: ' PLATFORM_API_KEY; printf '\n'
export PLATFORM_BASE_URL PLATFORM_API_KEY
```

后续示例统一读取这两个环境变量。其他终端可使用对应语法设置；单臂在初始化向导或模型设置中填写地址和 Key。双臂启动命令从本机文件读取 Key，可以由上面的环境变量创建该文件。

```bash
export PLATFORM_TOKEN_FILE="$HOME/.config/roboapi/dual-model.key"
mkdir -p "$(dirname "$PLATFORM_TOKEN_FILE")"
install -m 600 /dev/null "$PLATFORM_TOKEN_FILE"
printf '%s\n' "$PLATFORM_API_KEY" > "$PLATFORM_TOKEN_FILE"
```

**模型 ID** 使用当前密钥可用模型列表中的 `id`，不要根据展示名称猜测。查询方式见[获取模型](https://developers.pokebot.com/zh/docs/roboapi/latest/api-list-models.md)。

## 查看用量 [#查看用量]

在开发者控制台查看账户额度、调用用量和模型访问权限。可用额度与计费规则以账户页面显示为准。

RoboAPI 的单臂运行时和双臂控制台都会管理会话与回执。自行编程接入单臂或双臂时，参阅[连续任务与会话](https://developers.pokebot.com/zh/docs/roboapi/latest/model-contract.md)。

## 下一步 [#下一步]

[发送第一次请求](https://developers.pokebot.com/zh/docs/roboapi/latest/cloud-quickstart.md)，或 [安装 RoboAPI](https://developers.pokebot.com/zh/docs/roboapi/latest/install.md)。


> ## 文档索引
> 在此获取完整文档索引： https://developers.pokebot.com/zh/llms.txt?version=latest
> 请先使用此文件发现所有可用页面，再继续查阅具体内容。


# 第一次 API 调用 (/zh/docs/roboapi/latest/cloud-quickstart.md)

本页使用同一段 Python 示例联调单臂或双臂接口，验证请求和动作返回格式，并把结果打印到终端。

**首次双臂策略效果测试从[双臂接入与标定](https://developers.pokebot.com/zh/docs/roboapi/latest/connect-robot.md)开始。** 建议按默认的 [YAM 参考配置](https://developers.pokebot.com/zh/docs/roboapi/latest/dual-hardware.md#yam-参考配置)准备工位并选择 `yam`。用 RoboAPI Python 包完成试动和自查后，通过双臂控制台或本地 Policy 接口运行首测。

## 1. 准备环境 [#1-准备环境]

先在 [开发者控制台](https://platform.pokebot.com) 创建 API Key。安装 OpenAI Python SDK，并按 [账户与 API Key](https://developers.pokebot.com/zh/docs/roboapi/latest/cloud-console.md) 设置 `PLATFORM_BASE_URL` 和 `PLATFORM_API_KEY`。

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install openai
```

查询当前密钥可调用的模型：

```bash
curl --fail-with-body "$PLATFORM_BASE_URL/models" \
  -H "Authorization: Bearer $PLATFORM_API_KEY"
```

从返回列表选择模型，读取[模型 schema](https://developers.pokebot.com/zh/docs/roboapi/latest/api-model-schema.md)核对观测和会话要求。将模型 `id` 设置到 `PLATFORM_MODEL`。下面的值需要替换：

```bash
export PLATFORM_MODEL='<MODEL_ID>'
```

## 2. 准备观测 [#2-准备观测]

将机器人状态保存为 `state.json`，将 RGB PNG 图像按下表命名。按[观测与动作](https://developers.pokebot.com/zh/docs/roboapi/latest/inputs.md)核对相机顺序、法兰坐标与夹爪数值。

| 配置 | `state.json` | 图像文件 |
| --- | --- | --- |
| 单臂 | 8 个数值，姿态使用 `xyzw` 四元数 | `input.png` |
| 双臂 | 20 个数值，左臂在前，姿态使用 rot6d | `head.png`、`left-wrist.png`、`right-wrist.png` |

单臂清除 `PLATFORM_ROBOT`，使用[坐标标定](https://developers.pokebot.com/zh/docs/roboapi/latest/calibration.md)得到的模型任务坐标系。双臂将 `PLATFORM_ROBOT` 设置为[开放本体列表](https://developers.pokebot.com/zh/docs/roboapi/latest/api-list-robots.md)返回的 ID，例如 `yam`，并使用模型要求的法兰坐标系。

将指令改为画面中的任务：

```bash
export ROBOT_INSTRUCTION='将红色方块移到绿色方块旁边'
```

## 3. 请求动作 [#3-请求动作]

示例通过 `POST /sessions` 创建会话，使用返回的 ID 和轮次请求动作。完整接口见[创建会话](https://developers.pokebot.com/zh/docs/roboapi/latest/model-contract.md#1-创建会话)。

将下面代码保存为 `first_action.py`：

```python title="first_action.py"
import base64
import json
import math
import os
from pathlib import Path
from openai import OpenAI

robot = os.getenv("PLATFORM_ROBOT", "").strip()
width = 20 if robot else 8
filenames = ("head.png", "left-wrist.png", "right-wrist.png") if robot else ("input.png",)
state = json.loads(Path("state.json").read_text())
if (not isinstance(state, list) or len(state) != width or
    not all(type(v) in (int, float) and math.isfinite(v) for v in state)):
    raise ValueError(f"state.json must contain {width} finite numbers")
if not robot and not math.isclose(sum(v*v for v in state[3:7]), 1, abs_tol=1e-3):
    raise ValueError("Expected a normalized xyzw quaternion")
grippers = (state[9], state[19]) if robot else (state[7],)
if any(not 0 <= value <= 1 for value in grippers):
    raise ValueError("Expected gripper openings in [0, 1]")
images = []
for name in filenames:
    encoded = base64.b64encode(Path(name).read_bytes()).decode("ascii")
    images.append({"type": "image_url", "image_url": {"url": f"data:image/png;base64,{encoded}"}})
model = os.environ["PLATFORM_MODEL"]
binding = {"model": model, "robot": robot} if robot else {"model": model}

with OpenAI(
    base_url=os.environ["PLATFORM_BASE_URL"],
    api_key=os.environ["PLATFORM_API_KEY"],
    timeout=60,
    max_retries=0,
) as client:
    session = client.post(
        "/sessions",
        cast_to=dict,
        body=binding,
    )
    print("Session ID:", session["id"])
    pending = []
    try:
        response = client.chat.completions.create(
            model=model,
            metadata={
                "session_id": session["id"],
                "turn": str(session["next_turn"]),
            },
            messages=[{
                "role": "user",
                "content": [
                    {"type": "text", "text": json.dumps({
                        "instruction": os.environ["ROBOT_INSTRUCTION"],
                        "state": state,
                    })},
                    *images,
                ],
            }],
        )
        request_id = response.model_dump().get("request_id") or response._request_id
        print("Request ID:", request_id)
        message = response.choices[0].message
        calls = message.tool_calls or []
        if len(calls) != 1 or calls[0].type != "function" or calls[0].function.name != "execute_actions":
            raise ValueError("Expected exactly one execute_actions call")
        call = calls[0]
        # This example prints actions only: no steps were dispatched.
        pending = [message.model_dump(exclude_unset=True), {
            "role": "tool", "tool_call_id": call.id,
            "content": json.dumps({"executed_steps": 0, "status": "interrupted"}),
        }]
        actions = json.loads(call.function.arguments)["output"]
        if (not isinstance(actions, list) or not actions or not all(
            isinstance(row, list) and len(row) == width and all(
                type(v) in (int, float) and math.isfinite(v) for v in row
            ) for row in actions
        )):
            raise ValueError(f"Expected a nonempty array of {width} finite numbers per row")
        print("Actions:", len(actions))
        print("First action:", actions[0])
        print("Next turn:", response.metadata["next_turn"])
    finally:
        client.post(
            f"/sessions/{session['id']}/close",
            cast_to=dict,
            body={"reason": "stopped", "messages": pending},
        )
```

```bash
python first_action.py
```

示例成功后会打印 session ID、请求编号、动作数量和下一轮次。请求编号优先读取响应体中的 `request_id`；`response._request_id` 是读取响应头 `X-Request-ID` 的兜底。`finally` 中的回执为 `executed_steps: 0, status: interrupted`，因为示例没有执行动作；不能仅因请求成功就报告 `completed`。若推理或关闭请求超时，保存 session ID，先[查询该轮状态](https://developers.pokebot.com/zh/docs/roboapi/latest/model-contract.md)，不要直接重试或执行旧动作。

## 接入自己的控制循环 [#接入自己的控制循环]

开始任务时，先[创建会话](https://developers.pokebot.com/zh/docs/roboapi/latest/model-contract.md#1-创建会话)，保存返回的 session ID 和 `next_turn`。同一任务复用这个会话，按以下步骤循环：

1. 读取当前相机画面与机器人状态，按[观测与动作](https://developers.pokebot.com/zh/docs/roboapi/latest/inputs.md)准备输入。
2. 连同任务指令请求模型，在 `metadata` 中传入 session ID 和当前轮次。
3. 检查[动作格式](https://developers.pokebot.com/zh/docs/roboapi/latest/inputs.md#读取输出)，按控制器的坐标、速度与运动边界执行。
4. 采集新的观测，携带上一轮原始 assistant 消息和实际执行的[tool 回执](https://developers.pokebot.com/zh/docs/roboapi/latest/model-contract.md#3-报告执行结果并继续)，使用返回的 `next_turn` 继续调用。

任务结束时按[会话说明](https://developers.pokebot.com/zh/docs/roboapi/latest/model-contract.md#5-结束任务并关闭会话)提交最后的回执并关闭会话。停止或通信异常后，丢弃未执行的旧动作，并重新确认机器人状态。不要仅根据网络重试结果重复执行上一段动作。

如果希望使用现成的采集与执行流程，按[安装 RoboAPI](https://developers.pokebot.com/zh/docs/roboapi/latest/install.md)选择工位对应的控制台。需要其他语言时查看 [JavaScript 与 curl](https://developers.pokebot.com/zh/docs/roboapi/latest/javascript.md)；参数和错误处理分别见 [API 参考](https://developers.pokebot.com/zh/docs/roboapi/latest/cloud-api.md) 与 [调用错误](https://developers.pokebot.com/zh/docs/roboapi/latest/cloud-errors.md)。

需要连接工位控制器时，从[单臂工位](https://developers.pokebot.com/zh/docs/roboapi/latest/hardware.md)或[双臂工位](https://developers.pokebot.com/zh/docs/roboapi/latest/connect-robot.md)的接入指南开始。

## 检查接入正确性（必做） [#检查接入正确性必做]

逐项核对相机画面、机器人状态、法兰位置与朝向，以及会话调用。工位验收分别见[单臂检查清单](https://developers.pokebot.com/zh/docs/roboapi/latest/troubleshooting.md#调用前检查清单)和[双臂标定步骤](https://developers.pokebot.com/zh/docs/roboapi/latest/connect-robot.md#双臂标定)。全部检查通过后，再在设备上执行模型动作；修正配置后，重新采集观测并请求动作。
