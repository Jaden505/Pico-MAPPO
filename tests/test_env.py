import unittest

import numpy as np

from game.env import MAX_OTHER_AGENTS, OTHER_AGENT_FEATURE_DIM, GameEnv
from game.levels import get_levels


class TestGameEnv(unittest.TestCase):
    def setUp(self):
        self.levels = get_levels()

    def test_headless_state_and_observation_shapes(self):
        env = GameEnv(self.levels[0], visualize=False)
        state = env.get_state()
        observations = env.get_agent_observations()
        masks = env.get_action_masks()

        self.assertEqual(state.shape, (env.state_space_shape,))
        self.assertEqual(observations.shape, (4, env.actor_obs_dim))
        self.assertEqual(masks.shape, (4, env.action_space_shape))
        # Solo level spawns only slot 0.
        self.assertTrue(masks[0, 0])
        self.assertTrue(masks[0, 2])
        self.assertTrue(masks[0, 3])
        self.assertFalse(masks[1:].any())

    def test_solo_spawns_one_agent_and_zeros_other_agent_obs(self):
        env = GameEnv(self.levels[0], visualize=False)
        observations = env.get_agent_observations()

        self.assertEqual(env.mode, 'solo')
        self.assertEqual(len(env.agents), 1)
        self.assertTrue(np.all(observations[1:] == 0))
        other_slice = observations[0, -MAX_OTHER_AGENTS * OTHER_AGENT_FEATURE_DIM:]
        self.assertTrue(np.all(other_slice == 0))

    def test_coop_spawns_four_agents_with_other_agent_features(self):
        coop_level = next(level for level in self.levels if level['mode'] == 'coop')
        env = GameEnv(coop_level, visualize=False)
        observations = env.get_agent_observations()

        self.assertEqual(env.mode, 'coop')
        self.assertEqual(len(env.agents), 4)
        other_slice = observations[0, -MAX_OTHER_AGENTS * OTHER_AGENT_FEATURE_DIM:]
        self.assertTrue(np.any(other_slice != 0))
        self.assertEqual(env.get_action_masks().shape, (4, env.action_space_shape))

    def test_levels_are_isolated_and_reset_restores_mutable_entities(self):
        level = self.levels[5]
        original_height = level['static_obstacles'][2].height
        env_a = GameEnv(level, visualize=False)
        env_b = GameEnv(level, visualize=False)
        env_a.reset(level)
        env_b.reset(level)

        env_a.buttons[0].toggle()

        self.assertNotEqual(env_a.static_obstacles[2].height, env_b.static_obstacles[2].height)
        self.assertEqual(env_b.static_obstacles[2].height, original_height)
        self.assertEqual(level['static_obstacles'][2].height, original_height)

        env_a.reset(level)
        self.assertEqual(env_a.static_obstacles[2].height, original_height)

    def test_joint_step_completes_level_zero_with_scripted_policy(self):
        env = GameEnv(self.levels[0], visualize=False)
        env.reset(self.levels[0])
        terminated = False
        info = {}
        for _ in range(600):
            actions = [0] * 4
            for agent in env.agents:
                actions[agent.slot] = 3 if agent.jumping else 1
            _, _, terminated, _, info = env.step(actions)
            if terminated:
                break

        self.assertTrue(terminated)
        self.assertTrue(info['success'])
        self.assertFalse(info['dead'])
        self.assertEqual(info['exited_agents'], 1)
        self.assertEqual(info['spawned_agents'], 1)
        self.assertFalse(env.get_action_masks().any())

    def test_joint_step_rejects_wrong_action_count(self):
        env = GameEnv(self.levels[0], visualize=False)
        with self.assertRaises(ValueError):
            env.step([0, 0, 0])


if __name__ == '__main__':
    unittest.main()
