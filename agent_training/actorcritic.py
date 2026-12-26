import torch
import torch.nn as nn


def _init_layer(layer, gain):
    nn.init.orthogonal_(layer.weight, gain=gain)
    nn.init.constant_(layer.bias, 0.0)


def _init_mlp(module, hidden_gain, final_gain):
    layers = [m for m in module if isinstance(m, nn.Linear)]
    for layer in layers[:-1]:
        _init_layer(layer, hidden_gain)
    _init_layer(layers[-1], final_gain)


class ActorNetwork(nn.Module):
    """Shared decentralized actor conditioned on global state + agent id + ego features."""

    def __init__(self, in_dim, action_dim, hidden_dim=256):
        super().__init__()
        self.model = nn.Sequential(
            nn.Linear(in_dim, hidden_dim),
            nn.Tanh(),
            nn.Linear(hidden_dim, hidden_dim),
            nn.Tanh(),
            nn.Linear(hidden_dim, action_dim),
        )
        _init_mlp(self.model, hidden_gain=2 ** 0.5, final_gain=0.01)

    def forward(self, observations):
        return self.model(observations)


class CriticNetwork(nn.Module):
    """Centralized critic estimating team value from the global state."""

    def __init__(self, in_dim, hidden_dim=256):
        super().__init__()
        self.model = nn.Sequential(
            nn.Linear(in_dim, hidden_dim),
            nn.Tanh(),
            nn.Linear(hidden_dim, hidden_dim),
            nn.Tanh(),
            nn.Linear(hidden_dim, 1),
        )
        _init_mlp(self.model, hidden_gain=2 ** 0.5, final_gain=1.0)

    def forward(self, global_states):
        return self.model(global_states).squeeze(-1)
