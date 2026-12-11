"""Explicit Robotiq activation at the empty, cleared station."""
import argparse
import time

from hardware import Hardware, RobotiqModbus


def main():
    parser = argparse.ArgumentParser(description='初始化 Robotiq 2F-85。激活会使夹爪开合，请先确认指间和夹爪周围净空。')
    parser.add_argument('--clearance-confirmed', action='store_true', required=True)
    parser.parse_args()
    with Hardware() as hw:
        if hw.cfg.gripper.type != 'modbus':
            raise ValueError('当前工位未配置 Robotiq Modbus')
        hw._check_idle()
        hand = RobotiqModbus(hw.cfg.gripper)
        hand._open()
        try:
            hand._inst.serial.exclusive = True
            sample = hand._read_status()
            if sample['fault'] == 9:
                time.sleep(.1)
                sample = hand._read_status()
            if sample['fault']:
                raise RuntimeError(f"夹爪故障 {sample['fault']}")
            if sample['sta'] != 3:
                hand.activate()
            print('激活验收', hw._hand_status(hand))
        finally:
            hand._close()


if __name__ == '__main__':
    main()
