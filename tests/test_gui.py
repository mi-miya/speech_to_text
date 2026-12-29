"""ボタンがタスクバーの裏や画面の外に隠れないことの確認。"""
import unittest
from unittest import mock

from app import gui


class KeepVisibleTests(unittest.TestCase):
    def place(self, x, y, area=(0, 0, 3440, 1392)):
        with mock.patch.object(gui, "work_area_at", return_value=area):
            return gui.keep_visible(x, y, 56)

    def test_icon_behind_the_taskbar_is_moved_above_it(self):
        self.assertEqual((89, 1336), self.place(89, 1389))

    def test_visible_position_is_unchanged(self):
        self.assertEqual((4, 1174), self.place(4, 1174))

    def test_icon_outside_the_screen_is_brought_back(self):
        self.assertEqual((0, 0), self.place(-200, -50))
        self.assertEqual((3384, 1336), self.place(9000, 9000))

    def test_monitor_left_of_the_primary_is_respected(self):
        self.assertEqual((-1900, 984), self.place(-1900, 1030, (-1920, 0, 0, 1040)))

    def test_position_is_kept_when_the_work_area_is_unknown(self):
        self.assertEqual((89, 1389), self.place(89, 1389, None))


if __name__ == "__main__":
    unittest.main()
