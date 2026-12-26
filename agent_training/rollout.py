"""Episode rollout collection for MAPPO.

Workers are headless and hold their own GameEnv + ActorNetwork copy. The main
process samples curriculum levels and sends actor weights per episode task,
which keeps curriculum state single-threaded while environments run in parallel
processes (sidestepping the GIL on Apple Silicon).
"""

import os
from typing import Dict, List

import numpy as np
import torch
from torch.distributions import Categorical

from agent_training.actorcritic import ActorNetwork

_EMPTY_EVENTS = {'key': 0, 'door': 0, 'exit': 0, 'button': 0, 'coin': 0}


def masked_action_distribution(logits, action_masks, active_mask):
    """Mask invalid actions; keep inactive rows sampleable (they are ignored)."""
    safe_masks = np.array(action_masks, dtype=bool, copy=True)
    safe_masks[~np.asarray(active_mask, dtype=bool)] = True
    mask_tensor = torch.as_tensor(safe_masks, dtype=torch.bool, device=logits.device)
    masked_logits = logits.masked_fill(~mask_tensor, -1e9)
    return Categorical(logits=masked_logits)


def select_actions(actor, observations, action_masks, active_mask, greedy=False):
    """Run the actor for all 4 slots at once and return actions + old logprobs."""
    with torch.no_grad():
        obs_tensor = torch.as_tensor(observations, dtype=torch.float32)
        logits = actor(obs_tensor)
        distribution = masked_action_distribution(logits, action_masks, active_mask)
        if greedy:
            actions = torch.argmax(distribution.logits, dim=-1)
        else:
            actions = distribution.sample()
        logprobs = distribution.log_prob(actions)
    return actions.cpu().numpy().astype(np.int64), logprobs.cpu().numpy().astype(np.float32)


def collect_episode(env, actor, level, max_steps, seed=None, greedy=False) -> Dict:
    """Collect one episode of joint-tick transitions from an env."""
    if seed is not None:
        torch.manual_seed(int(seed))

    env.reset(level)
    actor.eval()

    global_states = []
    rewards = []
    active_masks = []
    actor_obs_valid = []
    actions_valid = []
    logprobs_valid = []
    action_masks_valid = []
    events_total = dict(_EMPTY_EVENTS)
    total_reward = 0.0
    terminated = False
    final_state = env.get_state()
    last_info = {}

    for _ in range(max_steps):
        global_state = env.get_state()
        active_mask = env.get_active_mask()
        action_masks = env.get_action_masks()
        actor_obs = env.get_agent_observations()

        actions, logprobs = select_actions(
            actor, actor_obs, action_masks, active_mask, greedy=greedy
        )
        final_state, reward, terminated, _, info = env.step(actions)

        global_states.append(global_state)
        rewards.append(float(reward))
        active_masks.append(active_mask)
        for slot in np.flatnonzero(active_mask):
            actor_obs_valid.append(actor_obs[slot])
            actions_valid.append(actions[slot])
            logprobs_valid.append(logprobs[slot])
            action_masks_valid.append(action_masks[slot])
        for key, value in info.get('events', {}).items():
            events_total[key] = events_total.get(key, 0) + int(value)
        total_reward += float(reward)
        last_info = info
        if terminated:
            break

    truncated = not terminated
    if actor_obs_valid:
        actor_obs_array = np.asarray(actor_obs_valid, dtype=np.float32)
        actions_array = np.asarray(actions_valid, dtype=np.int64)
        logprobs_array = np.asarray(logprobs_valid, dtype=np.float32)
        action_masks_array = np.asarray(action_masks_valid, dtype=bool)
    else:
        actor_obs_array = np.zeros((0, env.actor_obs_dim), dtype=np.float32)
        actions_array = np.zeros((0,), dtype=np.int64)
        logprobs_array = np.zeros((0,), dtype=np.float32)
        action_masks_array = np.zeros((0, env.action_space_shape), dtype=bool)

    min_distance = float(last_info.get('min_distance_to_door', 0.0))
    if not np.isfinite(min_distance):
        min_distance = 0.0

    stats = {
        'level_idx': int(last_info.get('level_idx', env.level_idx)),
        'mode': last_info.get('mode', getattr(env, 'mode', '')),
        'spawned_agents': int(last_info.get('spawned_agents', getattr(env, 'num_spawned_agents', 4))),
        'success': bool(last_info.get('success', False)),
        'terminated': bool(terminated),
        'truncated': bool(truncated),
        'dead': bool(last_info.get('dead', False)),
        'ticks': len(rewards),
        'return': float(total_reward),
        'min_distance_to_door': min_distance,
        'coins_collected': int(last_info.get('coins_collected', 0)),
        'exited_agents': int(last_info.get('exited_agents', 0)),
        'events': events_total,
    }

    return {
        'global_states': np.asarray(global_states, dtype=np.float32),
        'rewards': np.asarray(rewards, dtype=np.float32),
        'active_mask': np.asarray(active_masks, dtype=bool),
        'actor_obs': actor_obs_array,
        'actions': actions_array,
        'logprobs': logprobs_array,
        'action_masks': action_masks_array,
        'final_state': np.asarray(final_state, dtype=np.float32),
        'terminated': bool(terminated),
        'stats': stats,
    }


# ---------------------------------------------------------------------------
# Multiprocessing worker entry points (top-level for spawn)
# ---------------------------------------------------------------------------
_WORKER_STATE = {}


def init_worker():
    os.environ.setdefault('SDL_VIDEODRIVER', 'dummy')
    os.environ.setdefault('SDL_AUDIODRIVER', 'dummy')
    os.environ.setdefault('PYGAME_HIDE_SUPPORT_PROMPT', '1')
    torch.set_num_threads(1)

    from game.env import GameEnv
    from game.levels import get_levels

    levels = get_levels()
    env = GameEnv(levels[0], visualize=False)
    _WORKER_STATE['levels'] = levels
    _WORKER_STATE['env'] = env
    _WORKER_STATE['actor'] = None
    _WORKER_STATE['actor_dims'] = None


def run_episode_task(task):
    """Task payload: actor_state, obs_dim, action_dim, hidden_dim, level_idx, max_steps, seed, greedy."""
    (actor_state, actor_obs_dim, action_dim, hidden_dim,
     level_idx, max_steps, seed, greedy) = task
    state = _WORKER_STATE
    dims = (actor_obs_dim, action_dim, hidden_dim)
    if state['actor'] is None or state['actor_dims'] != dims:
        state['actor'] = ActorNetwork(actor_obs_dim, action_dim, hidden_dim)
        state['actor_dims'] = dims
    state['actor'].load_state_dict(actor_state)
    state['actor'].eval()

    level = state['levels'][int(level_idx)]
    return collect_episode(
        state['env'], state['actor'], level, int(max_steps), seed=seed, greedy=greedy
    )


def collect_rollout(executor, actor_state, actor_obs_dim, action_dim, hidden_dim,
                    scheduler, config, iteration, num_envs) -> List[Dict]:
    """Collect episodes in parallel waves until the rollout tick budget is met."""
    episodes = []
    total_ticks = 0
    task_index = 0

    while total_ticks < config.rollout_ticks:
        futures = []
        for _ in range(num_envs):
            level_idx = scheduler.sample_level_idx()
            seed = config.seed + iteration * 100000 + task_index
            payload = (
                actor_state, actor_obs_dim, action_dim, hidden_dim,
                level_idx, config.max_episode_steps, seed, False,
            )
            futures.append(executor.submit(run_episode_task, payload))
            task_index += 1
        for future in futures:
            episode = future.result()
            episodes.append(episode)
            total_ticks += int(episode['stats']['ticks'])

    return episodes
