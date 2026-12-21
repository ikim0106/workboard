import unittest

from workboard import macos


class TitleTest(unittest.TestCase):
    def test_strips_spinners_and_folder_suffix(self):
        self.assertEqual(macos.clean_title("✳ 26.12.18.1 rollout to 100%"), "26.12.18.1 rollout to 100%")
        self.assertEqual(macos.clean_title("⠙ Monitor rollout | RewardBoxAndroid", "/src/RewardBoxAndroid"), "Monitor rollout")
        self.assertEqual(macos.clean_title("Audit run | other-repo", "/src/RewardBoxAndroid"), "Audit run | other-repo")
        self.assertIsNone(macos.clean_title("✳ "))
        self.assertIsNone(macos.clean_title(None))


if __name__ == "__main__":
    unittest.main()
