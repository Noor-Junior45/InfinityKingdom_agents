import cv2
import numpy as np
from ppadb.client import Client as AdbClient

client = AdbClient(host="127.0.0.1", port=5037)
devices = client.devices()

if not devices:
    print("No device found!")
    exit()

device = devices[0]
print(f"Connected to: {device.serial}")

raw_png = device.screencap()
img_array = np.frombuffer(raw_png, np.uint8)
screen = cv2.imdecode(img_array, cv2.IMREAD_COLOR)

cv2.imwrite("screen_check.png", screen)
print("Saved screen_check.png successfully!")