"""Call the authenticated platform with recorded observations; never executes robot actions."""

import argparse
import base64
import getpass
import json
import os
from pathlib import Path

import httpx

CAMERAS = ("front", "left_wrist", "right_wrist")
DEFAULT_CAPTURE_TIMESTAMPS = {
    "awomo0.5-piper-digua": {
        "history": {
            "front": 1794453331.5277162,
            "left_wrist": 1794453331.5405555,
            "right_wrist": 1794453331.5146391,
        },
        "current": {
            "front": 1794453333.1288772,
            "left_wrist": 1794453333.1417122,
            "right_wrist": 1794453333.115798,
        },
    },
}


def encode_images(directory):
    result = {}
    for camera in CAMERAS:
        path = next(
            (
                directory / (camera + suffix)
                for suffix in (".jpg", ".jpeg", ".png")
                if (directory / (camera + suffix)).is_file()
            ),
            None,
        )
        if path is None:
            raise ValueError(f"Missing {camera}.jpg or {camera}.png in {directory}")
        mime = "image/png" if path.suffix == ".png" else "image/jpeg"
        result[camera] = (
            "data:" + mime + ";base64," + base64.b64encode(path.read_bytes()).decode()
        )
    return result


def build_payload(
    schema, model, current, state, instruction, history=None, timestamps=None
):
    contract = schema["input_contract"]
    if timestamps is None:
        timestamps = DEFAULT_CAPTURE_TIMESTAMPS.get(model)
    groups = []
    for spec in contract["image_groups"]:
        role = spec["role"]
        directory = current if role == "current" else history
        if directory is None:
            raise ValueError(
                "Provide --history with the earlier captures specified by the model schema"
            )
        group = dict(role=role, images=encode_images(directory))
        if timestamps is not None:
            group["timestamps"] = timestamps[role]
        groups.append(group)
    return dict(
        model=model,
        input_contract=contract["id"],
        image_layout="views",
        preprocessing="raw_views_v1",
        image_groups=groups,
        instruction=instruction,
        state=state,
        observation_id="offline-quickstart",
        include_model_image=True,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--base-url",
        default=os.getenv("PLATFORM_URL", "https://180.76.50.94:18082"),
        help="HTTPS API base URL. Defaults to PLATFORM_URL or the public platform.",
    )
    parser.add_argument("--model", default="ap337")
    parser.add_argument("--current", type=Path, default=Path("sample/current"))
    parser.add_argument("--state", type=Path, default=Path("sample/state.json"))
    parser.add_argument("--history", type=Path)
    parser.add_argument(
        "--timestamps", type=Path,
        help="Optional JSON with per-camera times, keyed by group. The awomo0.5-piper-digua defaults are built in.",
    )
    parser.add_argument(
        "--instruction",
        default="Put the blue block into the white plate with the right gripper.",
    )
    parser.add_argument("--output", type=Path, default=Path("results/api-result.json"))
    args = parser.parse_args()
    api_key = os.getenv("PLATFORM_API_KEY") or getpass.getpass("API Key: ")
    with httpx.Client(
        base_url=args.base_url.rstrip("/"), trust_env=False, timeout=180,
        headers={"Authorization": "Bearer " + api_key},
    ) as client:
        models = client.get("/v1/models")
        models.raise_for_status()
        if args.model not in {m["id"] for m in models.json()["data"]}:
            raise ValueError("Model not available; inspect GET /v1/models")
        response = client.get("/v1/models/" + args.model + "/schema")
        response.raise_for_status()
        state = json.loads(args.state.read_text())
        timestamps = (
            json.loads(args.timestamps.read_text()) if args.timestamps else None
        )
        payload = build_payload(
            response.json(),
            args.model,
            args.current,
            state,
            args.instruction,
            args.history,
            timestamps,
        )
        response = client.post("/v1/infer", json=payload)
        response.raise_for_status()
        result = response.json()
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2))
        actions = result["output"]
        print(
            json.dumps(
                dict(
                    model=result["model"],
                    shape=[len(actions), len(actions[0])],
                    saved_to=str(args.output),
                    robot_actions_sent=0,
                ),
                ensure_ascii=False,
            )
        )


if __name__ == "__main__":
    main()
