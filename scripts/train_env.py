import os

os.environ.setdefault('PYGAME_HIDE_SUPPORT_PROMPT', '1')

import argparse
import json
import logging
import multiprocessing
import random
import sys
import time
import warnings
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

warnings.filterwarnings('ignore', message='pkg_resources is deprecated.*')

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np
import pygame
import torch

from agent_training.level_scheduler import LevelScheduler
from agent_training.logger import MetricsLogger
from agent_training.ppo import MAPPO, PPOConfig
from agent_training.rollout import collect_rollout, init_worker, select_actions
from game.env import GameEnv
from game.levels import get_levels

logger = logging.getLogger(__name__)


def parse_args():
    parser = argparse.ArgumentParser(description='Train MAPPO agents on Pico Park levels')
    parser.add_argument('--iterations', type=int, default=100)
    parser.add_argument('--num-envs', type=int, default=4,
                        help='Number of parallel headless worker environments (M1: 4 is a good default)')
    parser.add_argument('--rollout-ticks', type=int, default=4096,
                        help='Minimum joint ticks collected per PPO iteration')
    parser.add_argument('--max-episode-steps', type=int, default=1200,
                        help='Joint ticks before an episode is truncated (~20s at 60Hz)')
    parser.add_argument('--ppo-epochs', type=int, default=4)
    parser.add_argument('--minibatch-size', type=int, default=512)
    parser.add_argument('--actor-lr', type=float, default=3e-4)
    parser.add_argument('--critic-lr', type=float, default=5e-4)
    parser.add_argument('--gamma', type=float, default=0.99)
    parser.add_argument('--gae-lambda', type=float, default=0.95)
    parser.add_argument('--clip', type=float, default=0.2)
    parser.add_argument('--entropy-coef', type=float, default=0.01)
    parser.add_argument('--value-coef', type=float, default=0.5)
    parser.add_argument('--max-grad-norm', type=float, default=0.5)
    parser.add_argument('--target-kl', type=float, default=0.03,
                        help='Early-stop PPO epochs when KL exceeds 1.5x target (<=0 disables)')
    parser.add_argument('--hidden-dim', type=int, default=256)
    parser.add_argument('--seed', type=int, default=42)
    parser.add_argument('--save-every', type=int, default=10)
    parser.add_argument('--demo-every', type=int, default=5,
                        help='Show one greedy visual demo episode every N iterations (0 disables)')
    parser.add_argument('--demo-max-steps', type=int, default=900,
                        help='Max joint ticks per visual demo episode')
    parser.add_argument('--run-dir', type=str, default=None)
    parser.add_argument('--resume', type=str, default=None)
    parser.add_argument('--torch-threads', type=int, default=4)
    return parser.parse_args()


def build_config(args):
    target_kl = args.target_kl if args.target_kl > 0 else None
    return PPOConfig(
        gamma=args.gamma,
        gae_lambda=args.gae_lambda,
        clip=args.clip,
        actor_lr=args.actor_lr,
        critic_lr=args.critic_lr,
        entropy_coef=args.entropy_coef,
        value_coef=args.value_coef,
        max_grad_norm=args.max_grad_norm,
        ppo_epochs=args.ppo_epochs,
        minibatch_size=args.minibatch_size,
        target_kl=target_kl,
        hidden_dim=args.hidden_dim,
        max_episode_steps=args.max_episode_steps,
        rollout_ticks=args.rollout_ticks,
        seed=args.seed,
    )


def set_global_seeds(seed):
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)


def save_checkpoint(path, ppo, scheduler, iteration):
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        'iteration': int(iteration),
        'ppo': ppo.state_dict(),
        'scheduler': scheduler.state_dict(),
    }
    torch.save(payload, path)


def load_checkpoint(path, ppo, scheduler):
    checkpoint = torch.load(path, map_location='cpu', weights_only=False)
    ppo.load_state_dict(checkpoint['ppo'])
    scheduler.load_state_dict(checkpoint['scheduler'])
    return int(checkpoint.get('iteration', -1)) + 1


def aggregate_episode_stats(episodes, level_before):
    stats_list = [episode['stats'] for episode in episodes]
    returns = [s['return'] for s in stats_list]
    lengths = [s['ticks'] for s in stats_list]
    successes = [1.0 if s['success'] else 0.0 for s in stats_list]
    distances = [s['min_distance_to_door'] for s in stats_list]
    current = [s for s in stats_list if s['level_idx'] == level_before]

    per_level = {}
    for s in stats_list:
        entry = per_level.setdefault(
            str(s['level_idx']),
            {'episodes': 0, 'successes': 0, 'return_sum': 0.0, 'ticks': 0},
        )
        entry['episodes'] += 1
        entry['successes'] += int(s['success'])
        entry['return_sum'] += float(s['return'])
        entry['ticks'] += int(s['ticks'])
    for entry in per_level.values():
        entry['success_rate'] = entry['successes'] / max(1, entry['episodes'])
        entry['mean_return'] = entry['return_sum'] / max(1, entry['episodes'])

    return {
        'stats_list': stats_list,
        'summary': {
            'num_episodes': len(stats_list),
            'total_ticks': int(sum(lengths)),
            'episode_return_mean': float(np.mean(returns)) if returns else 0.0,
            'episode_return_min': float(np.min(returns)) if returns else 0.0,
            'episode_return_max': float(np.max(returns)) if returns else 0.0,
            'episode_length_mean': float(np.mean(lengths)) if lengths else 0.0,
            'success_rate': float(np.mean(successes)) if successes else 0.0,
            'success_rate_current_level': (
                float(np.mean([1.0 if s['success'] else 0.0 for s in current]))
                if current else 0.0
            ),
            'current_level_episodes': len(current),
            'closest_distance_to_door_mean': float(np.mean(distances)) if distances else 0.0,
            'closest_distance_to_door_min': float(np.min(distances)) if distances else 0.0,
            'coins_collected_mean': float(np.mean([s['coins_collected'] for s in stats_list]))
            if stats_list else 0.0,
            'exited_agents_mean': float(np.mean([s['exited_agents'] for s in stats_list]))
            if stats_list else 0.0,
            'per_level': per_level,
        },
    }


def create_demo_env(levels):
    try:
        pygame.init()
        pygame.display.set_caption('Pico MAPPO Demo')
        return GameEnv(levels[0], visualize=True)
    except Exception as error:
        logger.warning('Could not create visual demo window: %s', error)
        return None


def run_demo(demo_env, actor, scheduler, iteration, max_steps):
    """Run one greedy visual episode on the current curriculum level."""
    level = scheduler.current_level
    demo_env.reset(level)
    if demo_env.quit_requested:
        return False
    actor.eval()
    total_reward = 0.0
    info = {'exited_agents': 0, 'min_distance_to_door': 0.0}
    terminated = False

    for step in range(max_steps):
        active_mask = demo_env.get_active_mask()
        action_masks = demo_env.get_action_masks()
        observations = demo_env.get_agent_observations()
        actions, _ = select_actions(
            actor, observations, action_masks, active_mask, greedy=True
        )
        _, reward, terminated, _, info = demo_env.step(actions)
        total_reward += float(reward)

        lines = [
            f"Iter {iteration} | Level {demo_env.level_idx} ({demo_env.mode}): "
            f"{demo_env.level.get('name', '')}",
            f"step {step + 1}/{max_steps} | reward {total_reward:.1f} | "
            f"minDoorDist {info.get('min_distance_to_door', 0):.0f}",
            f"exited {info.get('exited_agents', 0)}/{demo_env.num_spawned_agents} | "
            f"coins {info.get('coins_collected', 0)} | "
            f"success {info.get('success', False)}",
        ]
        demo_env.draw_overlay(lines)
        if demo_env.quit_requested:
            return False
        if terminated:
            break

    status = 'SUCCESS' if info.get('success') else (
        'DEAD' if info.get('dead') else ('TIMEOUT' if not terminated else 'END')
    )
    demo_env.draw_overlay([
        f"Iter {iteration} | Level {demo_env.level_idx} ({demo_env.mode}): "
        f"{demo_env.level.get('name', '')}",
        f"{status} | steps {demo_env.step_count} | reward {total_reward:.1f} | "
        f"minDoorDist {info.get('min_distance_to_door', 0):.0f}",
    ])
    pygame.event.pump()
    pygame.time.delay(400)
    return not demo_env.quit_requested


def main():
    args = parse_args()
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s %(levelname)s %(name)s: %(message)s',
    )
    if args.iterations <= 0:
        raise SystemExit('--iterations must be positive')
    if args.num_envs <= 0:
        raise SystemExit('--num-envs must be positive')
    if args.max_episode_steps <= 0 or args.rollout_ticks <= 0:
        raise SystemExit('Rollout and episode horizons must be positive')

    torch.set_num_threads(max(1, args.torch_threads))
    set_global_seeds(args.seed)

    run_dir = Path(args.run_dir) if args.run_dir else Path(
        'runs' / time.strftime('pico_mappo_%Y%m%d_%H%M%S')
    )
    run_dir.mkdir(parents=True, exist_ok=True)

    levels = get_levels()
    scheduler = LevelScheduler(levels, start_idx=0)
    template_env = GameEnv(levels[0], visualize=False)
    config = build_config(args)

    ppo = MAPPO(
        config,
        actor_obs_dim=template_env.actor_obs_dim,
        state_dim=template_env.state_space_shape,
        action_dim=template_env.action_space_shape,
        device='cpu',
    )

    start_iteration = 0
    if args.resume:
        start_iteration = load_checkpoint(args.resume, ppo, scheduler)
        logger.info('Resumed from %s at iteration %s', args.resume, start_iteration)

    (run_dir / 'config.json').write_text(
        json.dumps({'args': vars(args), 'ppo_config': vars(config)}, indent=2),
        encoding='utf-8',
    )
    metrics_logger = MetricsLogger(run_dir, append=bool(args.resume))
    logger.info(
        'Run directory: %s | obs=%s state=%s actions=%s | resume_iter=%s',
        run_dir, template_env.actor_obs_dim, template_env.state_space_shape,
        template_env.action_space_shape, start_iteration,
    )

    demo_env = None
    if args.demo_every > 0 and args.demo_max_steps > 0:
        demo_env = create_demo_env(levels)

    mp_context = multiprocessing.get_context('spawn')
    executor = ProcessPoolExecutor(
        max_workers=args.num_envs,
        mp_context=mp_context,
        initializer=init_worker,
    )

    last_completed = None
    try:
        for iteration in range(start_iteration, args.iterations):
            iteration_start = time.perf_counter()
            level_before = scheduler.level_idx

            actor_state = ppo.actor_state_dict()
            episodes = collect_rollout(
                executor, actor_state,
                template_env.actor_obs_dim, template_env.action_space_shape,
                config.hidden_dim, scheduler, config, iteration, args.num_envs,
            )
            train_metrics = ppo.update(episodes)
            iteration_end = time.perf_counter()

            aggregate = aggregate_episode_stats(episodes, level_before)
            for episode_index, stats in enumerate(aggregate['stats_list']):
                metrics_logger.log_episode(iteration, episode_index, stats)

            for stats in aggregate['stats_list']:
                scheduler.record_result(stats['level_idx'], stats['success'])
            level_after = scheduler.level_idx

            duration = iteration_end - iteration_start
            tick_count = aggregate['summary']['total_ticks']
            metrics = {
                'iteration': iteration,
                'level_idx': level_before,
                'level_after': level_after,
                'level_name': scheduler.levels[level_before].get('name', ''),
                'level_mode': scheduler.levels[level_before].get('mode', ''),
                'scheduler_success_rate': scheduler.success_rate,
                'duration_sec': duration,
                'ticks_per_sec': tick_count / max(duration, 1e-9),
                'total_agent_transitions': train_metrics.get('actor_transitions', 0),
                **aggregate['summary'],
                **train_metrics,
            }
            metrics_logger.log_iteration(iteration, metrics)
            last_completed = iteration

            if args.save_every > 0 and ((iteration + 1) % args.save_every == 0
                                       or iteration == args.iterations - 1):
                checkpoint_path = run_dir / 'checkpoints' / f'iter_{iteration:04d}.pt'
                save_checkpoint(checkpoint_path, ppo, scheduler, iteration)
                save_checkpoint(run_dir / 'checkpoints' / 'latest.pt', ppo, scheduler, iteration)
                logger.info('Saved checkpoint %s', checkpoint_path)

            if demo_env is not None and ((iteration + 1) % args.demo_every == 0):
                alive = run_demo(
                    demo_env, ppo.actor, scheduler, iteration, args.demo_max_steps
                )
                if not alive:
                    logger.info('Demo window closed; continuing training without visuals')
                    demo_env = None
    except KeyboardInterrupt:
        logger.info('Interrupted by user; saving latest checkpoint')
    finally:
        if last_completed is not None:
            save_checkpoint(run_dir / 'checkpoints' / 'latest.pt', ppo, scheduler, last_completed)
        executor.shutdown(wait=True, cancel_futures=True)
        metrics_logger.close()
        if demo_env is not None:
            pygame.quit()

    logger.info('Training finished. Logs in %s', run_dir)


if __name__ == '__main__':
    main()
