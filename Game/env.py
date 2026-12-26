from dataclasses import dataclass

import numpy as np
import pygame

from game.levels import MAX_BUTTONS_PER_LEVEL, clone_level
from game.player import Player
from game.utils import find_outer_x_limits, normalize_xposition, normalize_yposition

NUM_AGENTS = 4
AGENT_SPAWN_POSITIONS = [(100, 600), (250, 600), (400, 600), (550, 600)]
AGENT_COLORS = ['blue', 'yellow', 'red', 'green']
MAX_STATE_OBSTACLES = 10
INTERACTABLE_SLOTS = 1 + MAX_BUTTONS_PER_LEVEL + 1  # door, buttons, key
INTERACTABLE_DIM = 4  # x, y, flag, present
EGO_FEATURE_DIM = 21
# dx, dy, vx, vy, jumping, has_key, present
OTHER_AGENT_FEATURE_DIM = 7
MAX_OTHER_AGENTS = NUM_AGENTS - 1


@dataclass(frozen=True)
class RewardConfig:
    """Team reward weights designed around cooperative milestones."""

    key_bonus: float = 3.0
    door_bonus: float = 4.0
    exit_bonus: float = 4.0
    button_bonus: float = 3.0
    coin_bonus: float = 0.5
    success_bonus: float = 50.0
    death_penalty: float = 5.0
    time_penalty: float = 0.02
    distance_shaping: float = 0.002


class GameEnv:
    """Headless-safe cooperative platformer environment for 4 agents.

    Public contract used by training:
    - reset(level) -> global state
    - get_state() -> normalized global observation vector
    - get_agent_observations() -> (4, actor_obs_dim) symmetric ego-centric actor obs
      (environment + self ego + up to 3 other agents; zeros for absent slots)
    - get_action_masks() -> (4, action_dim) bool masks (False for absent/exited slots)
    - get_active_mask() -> (4,) bool mask
    - step(actions) -> (next_state, team_reward, terminated, truncated, info)
      where actions is a length-4 joint action list indexed by agent slot.

    Level mode `solo` spawns only slot 0; `coop` spawns all 4 agents.
    """

    def __init__(self, level, visualize=False, reward_config=None):
        self.visualize = visualize

        self.screen_width, self.screen_height = 1200, 800
        if visualize:
            self.screen = pygame.display.set_mode((self.screen_width, self.screen_height))
            self.clock = pygame.time.Clock()
            self._font = None

        self.agent_actions = ['stand', 'jump', 'left', 'right']
        self.num_agents = NUM_AGENTS
        self.action_space_shape = len(self.agent_actions)
        self.reward_config = reward_config or RewardConfig()
        self.MAX_DT = 1 / 60  # cap max dt to avoid large jumps
        self._xmin_limit, self._xmax_limit = self._empty_camera_limits()
        self._level_min_x = 0.0
        self._level_width = float(self.screen_width)
        self.quit_requested = False

        self.reset(level)
        self.state_space_shape = int(self.get_state().shape[0])
        self.actor_obs_dim = int(
            self.get_env_state().shape[0]
            + EGO_FEATURE_DIM
            + MAX_OTHER_AGENTS * OTHER_AGENT_FEATURE_DIM
        )

    def _empty_camera_limits(self):
        return find_outer_x_limits([], self.screen_width)

    # ------------------------------------------------------------------
    # Reset / level setup
    # ------------------------------------------------------------------
    def reset(self, level):
        # Every reset gets fresh Door/Key/Button/Rect objects so envs never share mutations.
        fresh_level = clone_level(level)
        self.level = fresh_level
        self.static_obstacles = fresh_level["static_obstacles"]
        self.door = fresh_level["door"]
        self.key = fresh_level["key"]
        self.buttons = fresh_level["buttons"]
        self.coins = fresh_level["coins"]
        self.level_idx = fresh_level["level_idx"]
        self.mode = fresh_level.get("mode", "solo" if self.level_idx <= 6 else "coop")
        self.num_spawned_agents = 1 if self.mode == "solo" else self.num_agents

        spawn_slots = [0] if self.mode == "solo" else list(range(self.num_agents))
        self.agents = []
        for slot in spawn_slots:
            agent = Player(AGENT_SPAWN_POSITIONS[slot], AGENT_COLORS[slot], visualize=self.visualize)
            agent.slot = slot
            self.agents.append(agent)

        self.done = False
        self.success = False
        self.dead = False
        self.reward = 0.0
        self.step_count = 0
        self.exited_count = 0
        self.coins_collected = 0
        self.min_distance_to_door = float('inf')

        self._xmin_limit, self._xmax_limit = find_outer_x_limits(self.agents, self.screen_width)
        self._compute_level_bounds()

        if self.visualize:
            self._handle_pygame_events()

        return self.get_state()

    def _compute_level_bounds(self):
        xs = []
        for obj in self.static_obstacles:
            xs.extend([obj.left, obj.right])
        xs.extend([self.door.rect.left, self.door.rect.right])
        if self.key is not None:
            xs.extend([self.key.rect.left, self.key.rect.right])
        for button in self.buttons:
            xs.extend([button.rect.left, button.rect.right])
        for coin in self.coins:
            xs.extend([coin.left, coin.right])
        if xs:
            self._level_min_x = float(min(xs))
            self._level_width = max(1.0, float(max(xs) - min(xs)))
        else:
            self._level_min_x = 0.0
            self._level_width = float(self.screen_width)

    # ------------------------------------------------------------------
    # Observation helpers
    # ------------------------------------------------------------------
    def _camera_limits(self):
        if self.agents:
            self._xmin_limit, self._xmax_limit = find_outer_x_limits(self.agents, self.screen_width)
        return self._xmin_limit, self._xmax_limit

    def _active_by_slot(self):
        return {agent.slot: agent for agent in self.agents}

    def _obstacle_values(self, xmin_limit, xmax_limit):
        obstacle_values = np.zeros((MAX_STATE_OBSTACLES, 4), dtype=np.float32)
        obstacle_count = 0
        for obj in self.static_obstacles:
            if obstacle_count >= MAX_STATE_OBSTACLES:
                break
            if obj.height <= 0 or not (xmin_limit < obj.left < xmax_limit):
                continue
            left = max(xmin_limit, obj.left)
            right = min(xmax_limit, obj.right)
            if right <= left:
                continue
            obstacle_values[obstacle_count] = [
                normalize_xposition(left, xmin_limit, xmax_limit),
                normalize_xposition(right, xmin_limit, xmax_limit),
                normalize_yposition(obj.top, self.screen_height),
                normalize_yposition(obj.bottom, self.screen_height),
            ]
            obstacle_count += 1
        return obstacle_values

    def _interactable_values(self, xmin_limit, xmax_limit):
        interactable_values = np.zeros(
            (INTERACTABLE_SLOTS, INTERACTABLE_DIM), dtype=np.float32
        )
        self._fill_interactable_row(
            interactable_values[0], self.door.rect.x, self.door.rect.y,
            self.door.is_open, True, xmin_limit, xmax_limit,
        )
        for i, button in enumerate(self.buttons[:MAX_BUTTONS_PER_LEVEL]):
            self._fill_interactable_row(
                interactable_values[1 + i], button.rect.x, button.rect.y,
                button.is_pressed, True, xmin_limit, xmax_limit,
            )
        if self.key is not None and not self.key.used:
            self._fill_interactable_row(
                interactable_values[INTERACTABLE_SLOTS - 1], self.key.rect.x, self.key.rect.y,
                self.key.holder is not None, True, xmin_limit, xmax_limit,
            )
        return interactable_values

    def get_env_state(self):
        """Environment-only global features (obstacles + interactables)."""
        xmin_limit, xmax_limit = self._camera_limits()
        obstacle_values = self._obstacle_values(xmin_limit, xmax_limit)
        interactable_values = self._interactable_values(xmin_limit, xmax_limit)
        return np.concatenate((
            obstacle_values.flatten(),
            interactable_values.flatten(),
        )).astype(np.float32)

    def _agent_values(self, xmin_limit, xmax_limit):
        active_by_slot = self._active_by_slot()
        agent_values = np.zeros((self.num_agents, 7), dtype=np.float32)
        for slot in range(self.num_agents):
            agent = active_by_slot.get(slot)
            if agent is None:
                continue
            agent_values[slot] = [
                (slot + 1) / self.num_agents,
                normalize_xposition(agent.x, xmin_limit, xmax_limit),
                normalize_yposition(agent.y, self.screen_height),
                agent.vx / (self.MAX_DT * agent.acx),
                agent.vy / (self.MAX_DT * agent.acy),
                1.0 if agent.jumping else 0.0,
                1.0 if agent.has_key else 0.0,
            ]
        return agent_values

    def get_state(self):
        """Normalized global state for the centralized critic (env + all agents)."""
        xmin_limit, xmax_limit = self._camera_limits()
        obstacle_values = self._obstacle_values(xmin_limit, xmax_limit)
        agent_values = self._agent_values(xmin_limit, xmax_limit)
        interactable_values = self._interactable_values(xmin_limit, xmax_limit)
        return np.concatenate((
            obstacle_values.flatten(),
            agent_values.flatten(),
            interactable_values.flatten(),
        )).astype(np.float32)

    def _fill_interactable_row(self, row, x, y, flag, present, xmin_limit, xmax_limit):
        if not present or x < xmin_limit or x > xmax_limit:
            return
        row[:] = [
            normalize_xposition(x, xmin_limit, xmax_limit),
            normalize_yposition(y, self.screen_height),
            1.0 if flag else 0.0,
            1.0,
        ]

    def _ego_features(self, agent):
        """Per-agent local/relative features so shared actors can break symmetry."""
        ax = agent.x + agent.width / 2
        ay = agent.y + agent.height / 2
        level_width = self._level_width
        features = np.zeros(EGO_FEATURE_DIM, dtype=np.float32)

        features[0] = (agent.x - self._level_min_x) / level_width
        features[1] = normalize_yposition(agent.y, self.screen_height)
        features[2] = agent.vx / (self.MAX_DT * agent.acx)
        features[3] = agent.vy / (self.MAX_DT * agent.acy)
        features[4] = 1.0 if agent.jumping else 0.0
        features[5] = 1.0 if agent.has_key else 0.0

        door_cx = self.door.rect.x + self.door.rect.width / 2
        door_cy = self.door.rect.y + self.door.rect.height / 2
        features[6] = (door_cx - ax) / level_width
        features[7] = (door_cy - ay) / self.screen_height
        features[8] = abs(self.door.left - agent.x) / level_width
        features[9] = 1.0 if self.door.is_open else 0.0

        if self.key is not None and not self.key.used:
            features[10] = 1.0 if self.key.holder is None else 0.0
            if self.key.holder is not None:
                key_x = self.key.holder.x + self.key.holder.width / 2
                key_y = self.key.holder.y + self.key.holder.height / 2
                features[12] = 1.0
            else:
                key_x = self.key.rect.x + self.key.rect.width / 2
                key_y = self.key.rect.y + self.key.rect.height / 2
            features[11] = (key_x - ax) / level_width
            features[13] = (key_y - ay) / self.screen_height
            features[14] = abs(key_x - ax) / level_width
        else:
            features[15] = 1.0 if (self.key is not None and self.key.used) else 0.0

        if self.buttons:
            nearest = min(self.buttons, key=lambda b: abs(b.rect.x - agent.x))
            btn_cx = nearest.rect.x + nearest.rect.width / 2
            btn_cy = nearest.rect.y + nearest.rect.height / 2
            features[16] = 1.0
            features[17] = (btn_cx - ax) / level_width
            features[18] = (btn_cy - ay) / self.screen_height
            features[19] = abs(nearest.rect.x - agent.x) / level_width
            features[20] = 1.0 if nearest.is_pressed else 0.0

        return features

    def _other_agent_features(self, agent):
        """Relative observations of up to 3 nearest other agents, sorted by proximity.

        Zero vector when no other agents are present (solo levels), so solo-trained
        actors transfer unchanged to coop levels where these features become populated.
        """
        features = np.zeros(
            (MAX_OTHER_AGENTS, OTHER_AGENT_FEATURE_DIM), dtype=np.float32
        )
        ax = agent.x + agent.width / 2
        ay = agent.y + agent.height / 2
        others = []
        for other in self.agents:
            if other is agent:
                continue
            ox = other.x + other.width / 2
            oy = other.y + other.height / 2
            dist_sq = (ox - ax) ** 2 + (oy - ay) ** 2
            others.append((dist_sq, other))
        others.sort(key=lambda item: item[0])

        for index, (_, other) in enumerate(others[:MAX_OTHER_AGENTS]):
            ox = other.x + other.width / 2
            oy = other.y + other.height / 2
            features[index] = [
                (ox - ax) / self._level_width,
                (oy - ay) / self.screen_height,
                other.vx / (self.MAX_DT * other.acx),
                other.vy / (self.MAX_DT * other.acy),
                1.0 if other.jumping else 0.0,
                1.0 if other.has_key else 0.0,
                1.0,
            ]
        return features.flatten()

    def get_agent_observations(self):
        """Symmetric ego-centric actor observations: [env, self ego, other agents].

        Inactive/absent agent slots return all-zero rows.
        """
        env_state = self.get_env_state()
        observations = np.zeros((self.num_agents, self.actor_obs_dim), dtype=np.float32)
        for agent in self.agents:
            observations[agent.slot] = np.concatenate((
                env_state,
                self._ego_features(agent),
                self._other_agent_features(agent),
            ))
        return observations

    def get_active_mask(self):
        mask = np.zeros(self.num_agents, dtype=bool)
        for agent in self.agents:
            mask[agent.slot] = True
        return mask

    def get_action_masks(self):
        masks = np.zeros((self.num_agents, self.action_space_shape), dtype=bool)
        for agent in self.agents:
            masks[agent.slot, 0] = True  # stand
            masks[agent.slot, 1] = not agent.jumping  # jump only meaningful when grounded
            masks[agent.slot, 2] = True  # left
            masks[agent.slot, 3] = True  # right
        return masks

    # ------------------------------------------------------------------
    # Dynamics
    # ------------------------------------------------------------------
    def _handle_pygame_events(self):
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                self.quit_requested = True

    def _apply_actions(self, actions, dt):
        if len(actions) != self.num_agents:
            raise ValueError(f"Expected {self.num_agents} joint actions, got {len(actions)}")
        for agent in list(self.agents):
            action_ind = int(actions[agent.slot])
            if not 0 <= action_ind < self.action_space_size:
                raise ValueError(f"Invalid action index {action_ind}")
            agent.handle_input(self.agent_actions[action_ind], dt)

    @property
    def action_space_size(self):
        return len(self.agent_actions)

    def _move_objects(self, xmin_limit, xmax_limit, dt):
        fallen = []
        for agent in list(self.agents):
            obstacles = self.static_obstacles + [
                other.rect for other in self.agents if other is not agent
            ]
            agent.move_and_collide(obstacles, xmin_limit, xmax_limit, dt)
            if self.visualize:
                agent.update_sprite(dt)
            if agent.y > self.screen_height or agent.y < 0:
                fallen.append(agent.slot)
        return fallen

    def _interact_objects(self, events):
        cfg = self.reward_config
        reward = 0.0
        for agent in list(self.agents):
            if self.key is not None and not self.key.used and self.key.holder is None:
                if agent.rect.colliderect(self.key.rect):
                    self.key.collect(agent)
                    agent.has_key = True
                    reward += cfg.key_bonus
                    events['key'] += 1

            if self.door is not None and agent.has_key and not self.door.is_open:
                if agent.rect.colliderect(self.door.rect):
                    self.door.toggle()
                    if self.key is not None:
                        self.key.used = True
                    reward += cfg.door_bonus
                    events['door'] += 1

            if agent.rect.colliderect(self.door.rect) and self.door.is_open:
                self.agents.remove(agent)
                self.exited_count += 1
                reward += cfg.exit_bonus
                events['exit'] += 1
                continue

            for button in self.buttons:
                if button.rect.colliderect(agent.rect) and not button.is_pressed:
                    button.toggle()
                    reward += cfg.button_bonus
                    events['button'] += 1

            for coin in list(self.coins):
                if coin.colliderect(agent.rect):
                    self.coins.remove(coin)
                    self.coins_collected += 1
                    reward += cfg.coin_bonus
                    events['coin'] += 1

        return reward

    def step(self, actions):
        """Advance the world one fixed tick for all agents simultaneously.

        Returns (next_state, team_reward, terminated, truncated, info).
        """
        if self.done:
            info = self._build_info(success=self.success, dead=self.dead, events={})
            return self.get_state(), 0.0, True, False, info

        dt = self.MAX_DT
        if self.visualize:
            self.clock.tick(60)
            self._handle_pygame_events()

        cfg = self.reward_config
        events = {'key': 0, 'door': 0, 'exit': 0, 'button': 0, 'coin': 0}
        active_before = list(self.agents)
        prev_distances = {
            agent.slot: abs(self.door.left - agent.x) for agent in active_before
        }
        xmin_limit, xmax_limit = self._camera_limits()

        self._apply_actions(actions, dt)
        fallen = self._move_objects(xmin_limit, xmax_limit, dt)
        self.dead = bool(fallen)
        reward = self._interact_objects(events)

        active_now_slots = {agent.slot for agent in self.agents}
        shape_sum = 0.0
        for agent in active_before:
            if agent.slot in active_now_slots:
                current = abs(self.door.left - agent.x)
                shape_sum += prev_distances[agent.slot] - current
        reward += cfg.distance_shaping * shape_sum

        reward -= cfg.time_penalty
        if self.dead:
            reward -= cfg.death_penalty

        success = (not self.dead) and len(self.agents) == 0
        if success:
            reward += cfg.success_bonus

        self.success = success
        self.reward = reward
        self.done = success or self.dead
        self.step_count += 1

        self._camera_limits()
        info = self._build_info(success=success, dead=self.dead, events=events)
        if self.visualize:
            self.draw_objects((self._xmin_limit, 0), dt)
        return self.get_state(), float(reward), self.done, False, info

    def _build_info(self, success, dead, events):
        if self.agents:
            closest = min(abs(self.door.left - agent.x) for agent in self.agents)
        else:
            closest = 0.0
        self.min_distance_to_door = min(self.min_distance_to_door, closest)

        return {
            'level_idx': self.level_idx,
            'mode': self.mode,
            'spawned_agents': int(self.num_spawned_agents),
            'success': bool(success),
            'dead': bool(dead),
            'active_mask': self.get_active_mask(),
            'closest_distance_to_door': float(closest),
            'min_distance_to_door': float(self.min_distance_to_door),
            'exited_agents': int(self.exited_count),
            'coins_collected': int(self.coins_collected),
            'events': dict(events),
            'step': int(self.step_count),
        }

    # ------------------------------------------------------------------
    # Rendering (demo only)
    # ------------------------------------------------------------------
    def draw_objects(self, offset, dt, show_coins=True):
        self.screen.fill((240, 240, 240))

        for g in self.static_obstacles:
            pygame.draw.rect(
                self.screen, (245, 141, 86),
                (g.x - offset[0], g.y - offset[1], g.width, g.height),
            )

        self.door.draw(self.screen, offset)

        if self.key:
            self.key.draw(self.screen, offset, dt)

        for button in self.buttons:
            button.draw(self.screen, offset)

        for a in self.agents:
            self.screen.blit(a.sprite, (a.x - offset[0], a.y - offset[1]))

        if show_coins:
            for c in self.coins:
                pygame.draw.ellipse(
                    self.screen, (255, 223, 0),
                    (c.x - offset[0], c.y - offset[1], c.width, c.height),
                )

        pygame.display.flip()

    def draw_overlay(self, lines):
        """Draw debug/demo text on top of the current visual frame."""
        if not self.visualize or not lines:
            return
        if self._font is None:
            pygame.font.init()
            self._font = pygame.font.SysFont(None, 24)
        rendered = [self._font.render(line, True, (20, 20, 20)) for line in lines]
        width = max(text.get_width() for text in rendered) + 20
        height = sum(text.get_height() for text in rendered) + 16
        panel = pygame.Surface((width, height), pygame.SRCALPHA)
        panel.fill((255, 255, 255, 205))
        y = 8
        for text in rendered:
            panel.blit(text, (10, y))
            y += text.get_height() + 2
        self.screen.blit(panel, (10, 10))
        pygame.display.flip()
