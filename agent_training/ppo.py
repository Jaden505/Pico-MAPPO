"""MAPPO-style trainer for cooperative multi-agent Pico Park.

Actors are decentralized (shared parameters, conditioned on global state + agent
one-hot + ego features) and the critic is centralized on the global state. All
agents act simultaneously on joint ticks and share a team reward. PPO updates
use GAE with value bootstrapping on time-limit truncation.
"""

from dataclasses import asdict, dataclass
from typing import Dict, List, Optional

import numpy as np
import torch
import torch.nn.functional as F
from torch.distributions import Categorical
from torch.optim import Adam

from agent_training.actorcritic import ActorNetwork, CriticNetwork


@dataclass
class PPOConfig:
    gamma: float = 0.99
    gae_lambda: float = 0.95
    clip: float = 0.2
    actor_lr: float = 3e-4
    critic_lr: float = 5e-4
    entropy_coef: float = 0.01
    value_coef: float = 0.5
    max_grad_norm: float = 0.5
    ppo_epochs: int = 4
    minibatch_size: int = 512
    target_kl: Optional[float] = 0.03
    hidden_dim: int = 256
    normalize_advantages: bool = True
    max_episode_steps: int = 1200
    rollout_ticks: int = 4096
    seed: int = 42


class MAPPO:
    def __init__(self, config: PPOConfig, actor_obs_dim: int, state_dim: int,
                 action_dim: int, device: str = 'cpu'):
        self.config = config
        self.device = torch.device(device)
        self.actor_obs_dim = actor_obs_dim
        self.state_dim = state_dim
        self.action_dim = action_dim

        self.actor = ActorNetwork(actor_obs_dim, action_dim, config.hidden_dim).to(self.device)
        self.critic = CriticNetwork(state_dim, config.hidden_dim).to(self.device)

        self.actor_optim = Adam(self.actor.parameters(), lr=config.actor_lr)
        self.critic_optim = Adam(self.critic.parameters(), lr=config.critic_lr)

    def actor_state_dict(self):
        return {k: v.detach().cpu() for k, v in self.actor.state_dict().items()}

    @staticmethod
    def compute_gae(rewards, values, gamma, gae_lambda, bootstrap_value):
        """Compute GAE advantages and returns for one episode (torch tensors)."""
        next_values = torch.cat([
            values[1:],
            torch.full((1,), float(bootstrap_value), dtype=values.dtype, device=values.device),
        ])
        deltas = rewards + gamma * next_values - values
        advantages = torch.zeros_like(deltas)
        running = torch.zeros((), dtype=values.dtype, device=values.device)
        for t in range(deltas.shape[0] - 1, -1, -1):
            running = deltas[t] + gamma * gae_lambda * running
            advantages[t] = running
        returns = advantages + values
        return advantages, returns

    def _prepare_batch(self, episodes):
        state_list, return_list, value_list = [], [], []
        actor_obs_list, action_list, logprob_list, adv_list = [], [], [], []
        action_mask_list = []
        cfg = self.config

        for episode in episodes:
            states = torch.as_tensor(episode['global_states'], dtype=torch.float32, device=self.device)
            rewards = torch.as_tensor(episode['rewards'], dtype=torch.float32, device=self.device)
            active_mask = np.asarray(episode['active_mask'], dtype=bool)  # (T, 4)
            with torch.no_grad():
                values = self.critic(states)
                if episode['terminated']:
                    bootstrap = 0.0
                else:
                    final_state = torch.as_tensor(
                        episode['final_state'], dtype=torch.float32, device=self.device
                    ).unsqueeze(0)
                    bootstrap = float(self.critic(final_state).item())

            advantages, returns = self.compute_gae(
                rewards, values, cfg.gamma, cfg.gae_lambda, bootstrap
            )
            state_list.append(states)
            value_list.append(values)
            return_list.append(returns)

            flat_mask = active_mask.reshape(-1)
            repeated_adv = advantages.repeat_interleave(4)
            adv_list.append(repeated_adv[torch.as_tensor(flat_mask, device=self.device)])

            actor_obs_list.append(torch.as_tensor(
                episode['actor_obs'], dtype=torch.float32, device=self.device
            ))
            action_list.append(torch.as_tensor(
                episode['actions'], dtype=torch.long, device=self.device
            ))
            logprob_list.append(torch.as_tensor(
                episode['logprobs'], dtype=torch.float32, device=self.device
            ))
            action_mask_list.append(torch.as_tensor(
                episode['action_masks'], dtype=torch.bool, device=self.device
            ))

        batch = {
            'states': torch.cat(state_list),
            'returns': torch.cat(return_list),
            'old_values': torch.cat(value_list),
            'actor_obs': torch.cat(actor_obs_list),
            'actions': torch.cat(action_list),
            'old_logprobs': torch.cat(logprob_list),
            'action_masks': torch.cat(action_mask_list),
            'advantages': torch.cat(adv_list) if adv_list else torch.zeros(0, device=self.device),
        }
        if cfg.normalize_advantages and batch['advantages'].numel() > 1:
            adv = batch['advantages']
            batch['advantages'] = (adv - adv.mean()) / (adv.std() + 1e-8)
        return batch

    def _actor_update_epoch(self, batch):
        cfg = self.config
        n_samples = batch['actor_obs'].shape[0]
        totals = {'actor_loss': 0.0, 'entropy': 0.0, 'approx_kl': 0.0, 'clip_fraction': 0.0}
        if n_samples == 0:
            return totals, 0.0

        permutation = torch.randperm(n_samples, device=self.device)
        for start in range(0, n_samples, cfg.minibatch_size):
            idx = permutation[start:start + cfg.minibatch_size]
            logits = self.actor(batch['actor_obs'][idx])
            masked_logits = logits.masked_fill(~batch['action_masks'][idx], -1e9)
            distribution = Categorical(logits=masked_logits)
            new_logprobs = distribution.log_prob(batch['actions'][idx])
            entropy = distribution.entropy().mean()

            old_logprobs = batch['old_logprobs'][idx]
            ratios = torch.exp(new_logprobs - old_logprobs)
            advantages = batch['advantages'][idx]
            surr1 = ratios * advantages
            surr2 = torch.clamp(ratios, 1 - cfg.clip, 1 + cfg.clip) * advantages
            policy_loss = -torch.min(surr1, surr2).mean()
            loss = policy_loss - cfg.entropy_coef * entropy

            self.actor_optim.zero_grad()
            loss.backward()
            torch.nn.utils.clip_grad_norm_(self.actor.parameters(), cfg.max_grad_norm)
            self.actor_optim.step()

            with torch.no_grad():
                log_ratio = new_logprobs - old_logprobs
                approx_kl = ((torch.exp(log_ratio) - 1) - log_ratio).mean()
                clip_fraction = ((ratios - 1).abs() > cfg.clip).float().mean()

            weight = idx.shape[0]
            totals['actor_loss'] += float(loss.item()) * weight
            totals['entropy'] += float(entropy.item()) * weight
            totals['approx_kl'] += float(approx_kl.item()) * weight
            totals['clip_fraction'] += float(clip_fraction.item()) * weight

        return totals, float(n_samples)

    def _critic_update_epoch(self, batch):
        cfg = self.config
        n_states = batch['states'].shape[0]
        total_loss = 0.0
        permutation = torch.randperm(n_states, device=self.device)
        for start in range(0, n_states, cfg.minibatch_size):
            idx = permutation[start:start + cfg.minibatch_size]
            predictions = self.critic(batch['states'][idx])
            mse = F.mse_loss(predictions, batch['returns'][idx])
            loss = cfg.value_coef * mse

            self.critic_optim.zero_grad()
            loss.backward()
            torch.nn.utils.clip_grad_norm_(self.critic.parameters(), cfg.max_grad_norm)
            self.critic_optim.step()
            total_loss += float(mse.item()) * idx.shape[0]

        return total_loss / max(1, n_states)

    def update(self, episodes: List[Dict]):
        """Run PPO epochs on collected episodes and return training metrics."""
        if not episodes:
            return {}

        batch = self._prepare_batch(episodes)
        with torch.no_grad():
            residuals = batch['returns'] - batch['old_values']
            returns_var = torch.var(batch['returns'], unbiased=False)
            if returns_var > 1e-12:
                explained_variance = 1.0 - torch.var(residuals, unbiased=False) / returns_var
            else:
                explained_variance = torch.tensor(0.0)
            old_values_metrics = {
                'explained_variance': float(explained_variance.item()),
                'value_mean': float(batch['old_values'].mean().item()),
                'returns_mean': float(batch['returns'].mean().item()),
            }

        totals = {'actor_loss': 0.0, 'entropy': 0.0, 'approx_kl': 0.0, 'clip_fraction': 0.0}
        critic_total = 0.0
        actor_samples = 0.0
        epochs_run = 0

        for _ in range(self.config.ppo_epochs):
            actor_stats, n_actor = self._actor_update_epoch(batch)
            critic_loss = self._critic_update_epoch(batch)
            for key in totals:
                totals[key] += actor_stats[key]
            actor_samples += n_actor
            critic_total += critic_loss
            epochs_run += 1

            epoch_kl = actor_stats['approx_kl'] / max(1.0, n_actor)
            if self.config.target_kl is not None and epoch_kl > 1.5 * self.config.target_kl:
                break

        metrics = {
            'actor_loss': totals['actor_loss'] / max(1.0, actor_samples),
            'critic_loss': critic_total / max(1, epochs_run),
            'entropy': totals['entropy'] / max(1.0, actor_samples),
            'approx_kl': totals['approx_kl'] / max(1.0, actor_samples),
            'clip_fraction': totals['clip_fraction'] / max(1.0, actor_samples),
            'explained_variance': old_values_metrics['explained_variance'],
            'value_mean': old_values_metrics['value_mean'],
            'returns_mean': old_values_metrics['returns_mean'],
            'ppo_epochs_run': epochs_run,
            'actor_transitions': int(batch['actor_obs'].shape[0]),
            'critic_states': int(batch['states'].shape[0]),
        }
        return metrics

    # ------------------------------------------------------------------
    # Checkpoints
    # ------------------------------------------------------------------
    def state_dict(self):
        return {
            'actor': self.actor.state_dict(),
            'critic': self.critic.state_dict(),
            'config': asdict(self.config),
            'actor_obs_dim': self.actor_obs_dim,
            'state_dim': self.state_dim,
            'action_dim': self.action_dim,
        }

    def load_state_dict(self, state):
        self.actor.load_state_dict(state['actor'])
        self.critic.load_state_dict(state['critic'])
