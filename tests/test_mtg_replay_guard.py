"""A legacy RAW checkpoint must never certify the active MTG forecast."""
from unittest.mock import patch

import pytest

from custom_components.adaptive_solar.core.replay import replay_forecast


@pytest.mark.parametrize("mtg", [None, {}, {"legacy_replay_scope": "raw_result_and_original_RAW_checkpoint_only"}])
def test_legacy_replay_explicitly_rejects_mtg_even_without_dependencies(mtg):
    event = {"kind": "forecast_issued", "payload": {"mtg_shade": mtg}}
    with patch("custom_components.adaptive_solar.core.replay.reconstruct_state") as reconstruct:
        with pytest.raises(ValueError, match="MTG forecast replay is not supported"):
            replay_forecast(event, [])
    reconstruct.assert_not_called()
