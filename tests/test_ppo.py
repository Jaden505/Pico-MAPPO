import unittest

import torch

from agent_training.actorcritic import ActorNetwork
from agent_training.ppo import MAPPO, PPOConfig
from agent_training.rollout import collect_episode
from game.env import GameEnv
from game.levels import get_levels


class TestMAPPO(unittest.TestCase):
    def test_compute_gae_matches_manual_values(self):
        rewards = torch.tensor([1.0, 2.0])
        values = torch.tensor([0.5, 1.0])
        advantages, returns = MAPPO.compute_gae(
            rewards, values, gamma=0.9, gae_lambda=1.0, bootstrap_value=3.0
        )
        self.assertAlmostEqual(advantages[1].item(), 3.7, places=5)
        self.assertAlmostEqual(advantages[0].item(), 4.73, places=5)
        self.assertAlmostEqual(returns[0].item(), 5.23, places=5)

    def test_collect_episode_flattening_and_update_metrics(self):
        levels = get_levels()
        env = GameEnv(levels[0], visualize=False)
        config = PPOConfig(
            hidden_dim=16, ppo_epochs=1, minibatch_size=8, max_episode_steps=8,
            rollout_ticks=8, seed=1,
        )
        ppo = MAPPO(
            config, actor_obs_dim=env.actor_obs_dim,
            state_dim=env.state_space_shape, action_dim=env.action_space_shape,
        )
        episode = collect_episode(env, ppo.actor, levels[0], max_steps=8, seed=123)

        stats = episode['stats']
        active_total = int(episode['active_mask'].sum())
        self.assertEqual(episode['global_states'].shape[0], stats['ticks'])
        self.assertEqual(episode['actor_obs'].shape[0], active_total)
        self.assertEqual(episode['actions'].shape[0], active_total)
        self.assertEqual(episode['logprobs'].shape[0], active_total)
        self.assertEqual(episode['action_masks'].shape, (active_total, env.action_space_shape))

        metrics = ppo.update([episode])
        for key in ('actor_loss', 'critic_loss', 'entropy', 'approx_kl', 'clip_fraction'):
            self.assertTrue(torch.isfinite(torch.tensor(metrics[key])), key)

    def test_actor_output_shape(self):
        levels = get_levels()
        env = GameEnv(levels[0], visualize=False)
        actor = ActorNetwork(env.actor_obs_dim, env.action_space_shape, hidden_dim=16)
        logits = actor(torch.zeros(4, env.actor_obs_dim))
        self.assertEqual(tuple(logits.shape), (4, env.action_space_shape))


if __name__ == '__main__':
    unittest.main()
