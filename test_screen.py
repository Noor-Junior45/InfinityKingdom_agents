import cv2
import numpy as np
from ppadb.client import Client as AdbClient


def capture_screen_check(output_path: str = "screen_check.png") -> bool:
    client = AdbClient(host="127.0.0.1", port=5037)
    devices = client.devices()

    if not devices:
        print("No device found!")
        return False

    device = devices[0]
    print(f"Connected to: {device.serial}")

    raw_png = device.screencap()
    img_array = np.frombuffer(raw_png, np.uint8)
    screen = cv2.imdecode(img_array, cv2.IMREAD_COLOR)

    cv2.imwrite(output_path, screen)
    print(f"Saved {output_path} successfully!")
    return True


if __name__ == "__main__":
    capture_screen_check()
