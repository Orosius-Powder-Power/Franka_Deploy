"""Single-arm input for the three deployed AP342 policies. No hardware access."""
import math

from .config import DEPLOYMENTS, LEFT_RANGES


def left_placeholder(schema):
    """Invert the loader's normalized zero for the absent arm, in API units."""
    training, weights, stats = DEPLOYMENTS[schema['model']]
    if (schema.get('training_id') != training or schema.get('weight_variant') != 'ema'
            or schema.get('weights_sha256') != weights or schema.get('statistics_sha256') != stats):
        raise ValueError('Awomo 部署权重或统计已变化，请重新核对单臂适配')
    low, high = LEFT_RANGES[training]
    # _normalize sets invalid slots to zero AFTER scaling. A physical zero
    # would encode J2 near -1, J3 near +1, and a fully closed gripper.
    left = [(a + b) / 2 for a, b in zip(low, high)]
    left[6] = (1 - left[6]) * .1
    return left


def arm_summary(state, rows):
    """Show if the dual-arm model mainly commanded the discarded arm."""
    parts = []
    for side, start in [('右臂', 7), ('左臂（忽略）', 0)]:
        peak = max(abs(row[j] - state[j]) for row in rows for j in range(start, start + 6))
        grip = max(abs(row[start + 6] - state[start + 6]) for row in rows)
        parts.append(f'{side} {math.degrees(peak):.1f}° / {grip * 1000:.1f} mm')
    return '相对起点最大关节变化 / 开度变化 · ' + ' · '.join(parts)
