import csv
import json
import time
from pathlib import Path

import numpy as np


ITERATION_FIELDS = [
    'iteration', 'wall_time', 'level_idx', 'level_after', 'level_name', 'level_mode',
    'num_episodes',
    'total_ticks', 'total_agent_transitions', 'episode_return_mean',
    'episode_return_min', 'episode_return_max', 'episode_length_mean',
    'success_rate', 'success_rate_current_level', 'current_level_episodes',
    'scheduler_success_rate', 'closest_distance_to_door_mean',
    'closest_distance_to_door_min', 'coins_collected_mean', 'exited_agents_mean',
    'actor_loss', 'critic_loss', 'entropy', 'approx_kl', 'clip_fraction',
    'explained_variance', 'duration_sec', 'ticks_per_sec',
]

EPISODE_FIELDS = [
    'iteration', 'episode_index', 'level_idx', 'mode', 'spawned_agents', 'success',
    'terminated', 'truncated', 'dead', 'ticks', 'episode_return',
    'min_distance_to_door', 'coins_collected', 'exited_agents', 'keys_collected',
    'buttons_pressed', 'doors_opened',
]


def _to_builtin(value):
    if isinstance(value, dict):
        return {str(k): _to_builtin(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_to_builtin(v) for v in value]
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, np.ndarray):
        return value.tolist()
    return value


class MetricsLogger:
    """Dependency-free CSV + JSONL + console trainer metrics logger."""

    def __init__(self, run_dir, append=False):
        self.run_dir = Path(run_dir)
        self.run_dir.mkdir(parents=True, exist_ok=True)

        iteration_path = self.run_dir / 'iteration_metrics.csv'
        episode_path = self.run_dir / 'episode_metrics.csv'
        iteration_mode = 'a' if append and iteration_path.exists() else 'w'
        episode_mode = 'a' if append and episode_path.exists() else 'w'

        self._iteration_file = open(iteration_path, iteration_mode, newline='')
        self._iteration_writer = csv.DictWriter(self._iteration_file, fieldnames=ITERATION_FIELDS)
        if iteration_mode == 'w':
            self._iteration_writer.writeheader()

        self._episode_file = open(episode_path, episode_mode, newline='')
        self._episode_writer = csv.DictWriter(self._episode_file, fieldnames=EPISODE_FIELDS)
        if episode_mode == 'w':
            self._episode_writer.writeheader()

        self._jsonl_file = open(self.run_dir / 'metrics.jsonl', 'a')

    def log_episode(self, iteration, episode_index, stats):
        events = stats.get('events', {})
        self._episode_writer.writerow({
            'iteration': iteration,
            'episode_index': episode_index,
            'level_idx': stats.get('level_idx'),
            'mode': stats.get('mode', ''),
            'spawned_agents': stats.get('spawned_agents', 0),
            'success': int(stats.get('success', False)),
            'terminated': int(stats.get('terminated', False)),
            'truncated': int(stats.get('truncated', False)),
            'dead': int(stats.get('dead', False)),
            'ticks': stats.get('ticks', 0),
            'episode_return': f"{stats.get('return', 0.0):.6f}",
            'min_distance_to_door': f"{stats.get('min_distance_to_door', 0.0):.3f}",
            'coins_collected': stats.get('coins_collected', 0),
            'exited_agents': stats.get('exited_agents', 0),
            'keys_collected': events.get('key', 0),
            'buttons_pressed': events.get('button', 0),
            'doors_opened': events.get('door', 0),
        })
        self._episode_file.flush()

    def log_iteration(self, iteration, metrics):
        payload = _to_builtin(metrics)
        payload.setdefault('iteration', iteration)
        payload.setdefault('wall_time', time.strftime('%Y-%m-%d %H:%M:%S'))

        row = {field: payload.get(field, '') for field in ITERATION_FIELDS}
        self._iteration_writer.writerow(row)
        self._iteration_file.flush()

        self._jsonl_file.write(json.dumps(payload, sort_keys=True) + '\n')
        self._jsonl_file.flush()

        mode = payload.get('level_mode', '')
        mode_suffix = f"/{mode}" if mode else ''
        print(
            f"[iter {payload['iteration']:04d}] "
            f"L{payload.get('level_idx', '?')}{mode_suffix} "
            f"eps={payload.get('num_episodes', 0)} "
            f"ret={payload.get('episode_return_mean', 0):.2f} "
            f"succ={payload.get('success_rate', 0):.2f} "
            f"cur_succ={payload.get('success_rate_current_level', 0):.2f} "
            f"minDist={payload.get('closest_distance_to_door_mean', 0):.0f} "
            f"act={payload.get('actor_loss', 0):.3f} "
            f"crit={payload.get('critic_loss', 0):.3f} "
            f"ent={payload.get('entropy', 0):.3f} "
            f"kl={payload.get('approx_kl', 0):.4f} "
            f"clip={payload.get('clip_fraction', 0):.3f} "
            f"ev={payload.get('explained_variance', 0):.3f} "
            f"t={payload.get('duration_sec', 0):.1f}s",
            flush=True,
        )

    def close(self):
        for file_handle in (
            self._iteration_file, self._episode_file, self._jsonl_file
        ):
            try:
                file_handle.close()
            except OSError:
                pass
