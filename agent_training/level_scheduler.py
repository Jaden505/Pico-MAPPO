# A scheduler to gradually increase levels and their difficulty while repeating
# recent/older episodes to prevent forgetting. Failures are recorded just like
# successes so advancement is based on true success rate over attempts.

import logging
import threading
from collections import deque

import numpy as np

logger = logging.getLogger(__name__)


class LevelScheduler:
    def __init__(self, levels, start_idx=0):
        self.levels = levels
        self.level_idx = start_idx
        self.current_level = levels[start_idx]

        self.N_RECENT_LEVELS = 2
        self.SUCCESS_RATE_WINDOW = 10
        self.SUCCESS_RATE_THRESHOLD = 0.7
        self.SAMPLE_PROBABILITIES = [0.7, 0.2, 0.1]
        self.recent_results = deque(maxlen=self.SUCCESS_RATE_WINDOW)
        self._lock = threading.RLock()

    def _level_probabilities(self):
        cp, rp, op = self.SAMPLE_PROBABILITIES
        probs = np.zeros(len(self.levels))
        if self.level_idx == 0:
            probs[0] = 1.0
            return probs

        probs[self.level_idx] = cp
        recent = list(range(max(0, self.level_idx - self.N_RECENT_LEVELS), self.level_idx))
        older = list(range(0, max(0, self.level_idx - self.N_RECENT_LEVELS)))
        if recent:
            probs[recent] += rp / len(recent)
        if older:
            probs[older] += op / len(older)
        elif recent:
            probs[recent] += op / len(recent)
        return probs / probs.sum()

    def sample_level_idx(self):
        """Sample a level index according to current/recent/older probabilities."""
        with self._lock:
            probs = self._level_probabilities()
            return int(np.random.choice(len(self.levels), p=probs))

    def sample_level(self):
        """Return the level dict for a sampled level index."""
        return self.levels[self.sample_level_idx()]

    def advance_level(self):
        with self._lock:
            if self.level_idx < self.n_levels - 1:
                self.level_idx += 1
                self.current_level = self.levels[self.level_idx]
                self.recent_results.clear()
                logger.info("Level up! Moving to level %s", self.level_idx)
                return True
            logger.info("Already at highest level (%s).", self.level_idx)
            return False

    def record_result(self, level_idx, success):
        """Record every outcome for the current curriculum level.

        Returns True if this result caused the scheduler to advance.
        """
        with self._lock:
            if level_idx != self.level_idx:
                return False
            self.recent_results.append(1 if success else 0)
            if len(self.recent_results) < self.SUCCESS_RATE_WINDOW:
                return False
            success_rate = sum(self.recent_results) / len(self.recent_results)
            if success_rate >= self.SUCCESS_RATE_THRESHOLD:
                return self.advance_level()
            return False

    @property
    def success_rate(self):
        with self._lock:
            if not self.recent_results:
                return 0.0
            return sum(self.recent_results) / len(self.recent_results)

    def state_dict(self):
        with self._lock:
            return {
                'level_idx': self.level_idx,
                'recent_results': list(self.recent_results),
            }

    def load_state_dict(self, state):
        with self._lock:
            self.level_idx = int(state['level_idx'])
            self.current_level = self.levels[self.level_idx]
            self.recent_results = deque(
                state.get('recent_results', []), maxlen=self.SUCCESS_RATE_WINDOW
            )

    @property
    def n_levels(self):
        return len(self.levels)
