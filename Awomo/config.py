"""Awomo API, camera contract and calibration data for deployed models."""
import os
from pathlib import Path

BASE_URL = 'https://180.76.50.94:18082/v1/'
DEFAULT_TOKEN_FILE = Path.home() / '.config/fr3-workbench/awomo.key'
MODELS = {
    'ap342-t0034-shared-q-ema120000': 'T0034',
    'ap342-t0065-shared-q-ema240000': 'T0065',
    'awomo0.5-piper-digua': 'awomo0.5-piper-digua',
}
CAMERAS = ['front', 'left_wrist', 'right_wrist']
FRAME_SIZE = (640, 360)
HISTORY_S = 1.6
HISTORY_TOLERANCE_S = .12
VIEW_SKEW_S = .10
LAYOUT = 'left_joints_1_to_6,left_gripper,right_joints_1_to_6,right_gripper'


# NeMo_Wan 5a0d0a93, Automodel/docs/data_records/{shared_qstats_20261110,
# beiren_expanded_20261113}/training_normalization_q01_q99.json.
# robot_state_abs80 slots 0..5,16 only. Slot 16 is closedness, not metres.
LEFT_RANGES = {
    'T0034': (
        (-1.1158688068389893, -0.000593111093621701, -2.160284996032715, -1.7338905334472656,
         -1.2065623998641968, -2.0040526390075684, 0.004999995231628418),
        (0.7343587875366211, 2.368185043334961, 0.004884319845587015, 1.7355035543441772,
         1.2253849506378174, 2.06943416595459, 1.0),
    ),
    'T0065': (
        (-1.110234260559082, -0.00015699600044172257, -2.170437812805176, -1.734055757522583,
         -1.2066538333892822, -2.0262768268585205, 0.004999995231628418),
        (0.7425576448440552, 2.391677141189575, 0.0033667776733636856, 1.7415486574172974,
         1.225751280784607, 2.11503267288208, 1.0),
    ),
}

T0034_WEIGHTS = '55ad68ecda6f33f9f65888b1de0446a5ce8a03c5d5d81c98d4fde2ca7b414dea'
DIGUA = 'awomo0.5-piper-digua'
# Bind to both hashes. The Digua endpoint shares T0034 weights but publishes
# different statistics. Paired probes matched the input hashes, not the outputs.
DEPLOYMENTS = {
    'ap342-t0034-shared-q-ema120000': (
        'T0034', T0034_WEIGHTS, 'd8a7a4b0451651c2700ee32f17c87e773a953aa842b22bc7e4cf582a9720e2ef'),
    'ap342-t0065-shared-q-ema240000': (
        'T0065', '753105a1f18c13fe60f904bf9e41a4326326f0ab7c2330caa085ffa67815467b',
        '72f496bd2682e54b40588b625d5f2db8ec58fec7c6edb744bcf4d71a11cef7d8'),
    DIGUA: ('T0034', T0034_WEIGHTS, '0907d4d8bc6341da544e8137661b5bfb88488fce8b8b5cd152255a5bff2d687e'),
}


def api_key():
    key = os.getenv('AWOMO_API_KEY', '').strip()
    if not key:
        path = Path(os.getenv('AWOMO_TOKEN_FILE', DEFAULT_TOKEN_FILE)).expanduser()
        if path.is_file():
            key = path.read_text().strip()
    if not key:
        raise RuntimeError('请在控制机运行 Awomo/setup_awomo.py 配置 Awomo 密钥')
    return key
