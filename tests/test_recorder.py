"""録音を捨てるかどうかの判定。数値は logs/history に残っていた実際の録音のもの。"""
import unittest

from app.recorder import silence_reason

# 既定の設定
THRESHOLDS = dict(silence_threshold=500, noise_floor=200)


class SilenceReasonWithVadTests(unittest.TestCase):
    def reason(self, rms, max_amp):
        return silence_reason(rms, max_amp, vad_filter=True, **THRESHOLDS)

    def test_quiet_speech_is_kept(self):
        # 26 秒の録音。以前は最大振幅が閾値未満で捨てたが、120 文字ぶんの声が入っていた
        self.assertIsNone(self.reason(12.4, 268))
        self.assertIsNone(self.reason(12.5, 163))

    def test_speech_with_long_pauses_is_kept(self):
        # 168 秒の録音。黙っている時間が長く RMS が下がり、以前は丸ごと捨てていた
        self.assertIsNone(self.reason(48.9, 4334))
        self.assertIsNone(self.reason(180.6, 1590))

    def test_a_muted_microphone_is_skipped(self):
        self.assertEqual("muted", self.reason(0.5, 2))


class SilenceReasonWithoutVadTests(unittest.TestCase):
    """VAD がオフなら、これまでどおり設定の閾値で判定する。"""

    def reason(self, rms, max_amp):
        return silence_reason(rms, max_amp, vad_filter=False, **THRESHOLDS)

    def test_low_peak_is_skipped(self):
        self.assertEqual("max_amp_below_silence_threshold", self.reason(12.4, 268))

    def test_low_rms_is_skipped(self):
        self.assertEqual("rms_below_noise_floor", self.reason(180.6, 1590))

    def test_normal_speech_is_kept(self):
        self.assertIsNone(self.reason(1008, 9572))

    def test_a_muted_microphone_is_skipped(self):
        self.assertEqual("muted", self.reason(0.5, 2))


if __name__ == "__main__":
    unittest.main()
