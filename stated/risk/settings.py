"""Named parameters for the risk model and its optional inputs."""

from __future__ import annotations

from .engine import Config

TUNED_V1 = dict(
    hl_level_spec=2,
    hl_spec=30,
    corr_shrink=0.0,
    hl_corr=120,
    hl_factor_var=10,
    revert_factor=5,
    block_hl=(("market", 5),),
    block_revert=(("market", 20),),
)


OPTIONS_V1 = dict(w_spec=0.6, w_market=0.6, w_spill=0.15, w_event=0.9, share_classes=True)


OPTIONS_V2 = dict(w_spec=0.0, w_market=0.6, w_spill=0.0, w_event=0.9, share_classes=True,
                  k_level=0.6, k_factor=0.3, k_spec=0.8)


BLOCK_V1 = dict(unexp_window=250, unexp_margin=1.0)


PAIRS_V1 = dict(pair_prior_rho=0.99)


ENGINE_V2 = dict(spec_update="out", hl_corr=40, hl_corr_long=120, revert_corr=3, learn_slow_corr=True)


TAILS_V1 = dict(tails="all", knot=2.0)


RECORD_V1 = dict(
    mix=dict(blend=0.5),
    exposures=dict(use_groups=False, customers=True),
    engine=dict(ev_blocks=("line", "customer")),
)


CORRECT_V1 = dict(xc_tau=0.3, xc_drift=0.005)


PEERS_V1 = dict(peer_shrink=0.4, peer_shrink_far=0.8)


RELEASE_V1 = dict(ev_level_memory=250, ev_long_common=1.0, pair_release_own=0.1)


AMENDMENT_V1 = dict(peer_release=0.25, leftover_weight=0.15)


OPTIONS_V3 = {**OPTIONS_V2, "input": "blend"}


DEALS_V1 = dict(floor_premium=0.15, above_offer=0.05, share_legs=True, keep_overlay=True)


CALENDAR_V2 = dict(fallback=True)
DEAL_TABLE_V2 = dict(followups=True)
PEERS_V2 = dict(PEERS_V1, peer_keep_noise=0.20, peer_keep_noise_far=0.30)


PEERS_V3 = dict(PEERS_V2, peer_line_near=True, peer_keep_noise_close=0.14, peer_line_mean=0.03, peer_keep_noise_cross=5.0)


CLOSENESS_V1 = dict(full_at=0.7)


NEW_STOCKS_V1 = dict(new_level=True)


REACH_V1 = dict(peer_release_rise=0.5, peer_release_adds=True)


BLOCK_V2 = dict(BLOCK_V1, unexp_past=750, unexp_half_life=180.0, unexp_max=15)
MEMBERSHIP_V1 = dict(weight=0.5, map="soft")
MOVES_V1 = dict(move_cuts=(2.0, 5.0))


def tuned(engine: int = 2, **overrides) -> Config:
    return Config(**{**TUNED_V1, **(ENGINE_V2 if engine >= 2 else {}), **overrides})


def main(**overrides) -> Config:
    """Parameters of the current model. Post-release size buckets are opt-in."""
    defaults = {**BLOCK_V2, **PAIRS_V1, **CORRECT_V1, **RELEASE_V1, **AMENDMENT_V1,
                **NEW_STOCKS_V1, **PEERS_V3, **REACH_V1, **MOVES_V1,
                "xc_blocks": ("industry",), "peer_blocks": ("industry",)}
    return tuned(**(defaults | overrides))
