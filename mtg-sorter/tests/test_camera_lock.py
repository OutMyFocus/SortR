"""A sort run holds the Pi camera's exposure, colour and focus (camera.PiCapture.lock_picture)."""

from mtgscanner import camera


class FakeCam:
    camera_controls = {"AfMode": None}

    def __init__(self):
        self.sent = []

    def capture_metadata(self):
        return {"ExposureTime": 12000, "AnalogueGain": 2.5, "ColourGains": (1.8, 1.6), "LensPosition": 8.3}

    def set_controls(self, controls):
        self.sent.append(dict(controls))


def _capture(focus_cm=None):
    cap = camera.PiCapture.__new__(camera.PiCapture)
    cap.cam, cap.has_focus, cap.focus_cm = FakeCam(), True, focus_cm
    return cap


def test_locking_holds_what_the_camera_settled_on():
    cap = _capture()
    assert cap.lock_picture(True)
    sent = cap.cam.sent[-1]
    assert sent["AeEnable"] is False and sent["AwbEnable"] is False
    assert sent["ExposureTime"] == 12000 and sent["AnalogueGain"] == 2.5 and sent["ColourGains"] == (1.8, 1.6)
    assert sent["AfMode"] == 0 and sent["LensPosition"] == 8.3      # it was focusing by itself


def test_a_focus_picked_by_hand_is_left_alone_and_unlocking_lets_go():
    cap = _capture(focus_cm=12)
    cap.lock_picture(True)
    assert "LensPosition" not in cap.cam.sent[-1]
    assert cap.lock_picture(False)
    assert cap.cam.sent[0] == {"AeEnable": True, "AwbEnable": True} or {"AeEnable": True, "AwbEnable": True} in cap.cam.sent
    assert cap.cam.sent[-1] == camera.focus_controls(12)


def test_a_camera_that_refuses_says_so():
    cap = _capture()

    def refuse(_):
        raise RuntimeError("no")
    cap.cam.set_controls = refuse
    assert cap.lock_picture(True) is False
