import unittest

from agent_training.level_scheduler import LevelScheduler


class TestLevelScheduler(unittest.TestCase):
    def setUp(self):
        self.levels = [{'level_idx': i, 'name': f'L{i}'} for i in range(3)]

    def test_failures_prevents_advancement(self):
        scheduler = LevelScheduler(self.levels, start_idx=0)
        for _ in range(scheduler.SUCCESS_RATE_WINDOW):
            scheduler.record_result(0, False)

        self.assertEqual(scheduler.level_idx, 0)
        self.assertEqual(scheduler.success_rate, 0.0)

    def test_advances_after_success_window(self):
        scheduler = LevelScheduler(self.levels, start_idx=0)
        advanced = False
        for _ in range(scheduler.SUCCESS_RATE_WINDOW):
            advanced = scheduler.record_result(0, True)

        self.assertTrue(advanced)
        self.assertEqual(scheduler.level_idx, 1)

    def test_below_threshold_does_not_advance(self):
        scheduler = LevelScheduler(self.levels, start_idx=1)
        for index in range(scheduler.SUCCESS_RATE_WINDOW):
            scheduler.record_result(1, index < 9)  # 9/12 = 0.75 < 0.8

        self.assertEqual(scheduler.level_idx, 1)

    def test_state_dict_round_trip(self):
        scheduler = LevelScheduler(self.levels, start_idx=0)
        for _ in range(scheduler.SUCCESS_RATE_WINDOW):
            scheduler.record_result(0, True)
        state = scheduler.state_dict()

        restored = LevelScheduler(self.levels, start_idx=0)
        restored.load_state_dict(state)

        self.assertEqual(restored.level_idx, scheduler.level_idx)
        self.assertEqual(restored.success_rate, scheduler.success_rate)


if __name__ == '__main__':
    unittest.main()
