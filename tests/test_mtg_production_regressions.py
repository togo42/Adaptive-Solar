"""Native counterexamples for production review claims, without live HA access."""
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from importlib.metadata import requires
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from freezegun import freeze_time
from homeassistant.loader import Manifest
import probatio as vol
import pytest

from custom_components.adaptive_solar import config_flow, services
from custom_components.adaptive_solar.coordinator import AdaptiveSolarCoordinator
from custom_components.adaptive_solar.core.models import InverterConfig, StringConfig
from custom_components.adaptive_solar.core.mtg_shade import read_mtg_handoff
from custom_components.adaptive_solar.core.shading import BeamShadeTable
from custom_components.adaptive_solar.core.replay import hydrate_forecast
from custom_components.adaptive_solar.diagnostics import async_get_config_entry_diagnostics
from tests.test_mtg_shade import NOW, SITE, handoff, mtg_step
from tests.test_mtg_shade_coordinator import instance, physics_seams, put_handoff, sources


def test_supported_minimum_version_metadata_is_in_hacs_not_native_manifest():
    root = Path(__file__).resolve().parents[1]
    hacs = json.loads((root / 'hacs.json').read_bytes())
    manifest = json.loads((root / 'custom_components/adaptive_solar/manifest.json').read_bytes())
    assert hacs['homeassistant'] == '2026.10.2'
    assert 'homeassistant' not in Manifest.__annotations__
    assert 'homeassistant' not in manifest


@pytest.mark.parametrize('gap,edge', [(0, 180), (60, 120), (288, 0)])
def test_partial_single_cell_baseline_is_its_original_mean_on_exact_measured_support(gap, edge):
    from custom_components.adaptive_solar.coordinator import join_training
    from custom_components.adaptive_solar.core.measurement import integrate_original
    from tests.test_measurement_gap_tolerance import START, native, rich_forecast

    row = rich_forecast()
    middle, end = START + timedelta(minutes=30), START + timedelta(hours=1)
    pieces = [native(START + timedelta(seconds=edge), middle, power=600),
              native(middle + timedelta(seconds=gap), end, power=1500)]
    originals = deepcopy((row, pieces))
    sample, = join_training([row], pieces)
    baseline, features = integrate_original([row], sample.measurement_support)
    assert sample.baseline_w == baseline == features['baseline_w']
    for name, value in row['features'].items():
        assert sample.features[name] == pytest.approx(value)
        assert features[name] == pytest.approx(value)
    seconds = sum((b - a).total_seconds() for a, b in sample.measurement_support)
    assert sample.actual_w * seconds / 3_600_000 == pytest.approx(sum(p['energy_kwh'] for p in pieces))
    assert sample.features['lead_hours'] == row['features']['lead_hours']
    assert sample.features['measurement_coverage_fraction'] == pytest.approx(seconds / 3600)
    assert (row, pieces) == originals


@pytest.mark.parametrize('enabled,mtg_failure', [(False, False), (True, False), (True, True)])
async def test_raw_bias_shadow_excludes_only_selected_mtg_stage_even_during_error_fallback(hass, enabled, mtg_failure):
    base, entry = instance(hass, enabled=enabled, export=True)
    await base.async_close()
    site = replace(base.site, strings=(*base.site.strings, StringConfig('s-ac', 'ac', 5, 30, 180)),
                   inverters=(*base.site.inverters, InverterConfig('ac', 5)))
    hass.config_entries.async_update_entry(entry, data={'site': site.to_dict()})
    active = AdaptiveSolarCoordinator(hass, entry, site, base.client)

    class Bias:
        status = {}
        evaluated_at = NOW

        def __init__(self, **kwargs):
            pass

        def fit(self, samples, now):
            pass

        def predict(self, inverter, features, baseline, cap):
            return SimpleNamespace(status='shadow_bias_candidate', power_w=min(cap, baseline * .9))

    p1, p2, p3 = physics_seams()
    with freeze_time(NOW, real_asyncio=True), p1, p2, p3, patch(
            'custom_components.adaptive_solar.coordinator.EarlyBiasShadow', Bias):
        put_handoff(hass)
        sources(hass)
        try:
            if mtg_failure:
                with patch.object(active, '_calculate_mtg', side_effect=ValueError('synthetic failure')):
                    result = await active._async_update_data()
                assert active.mtg_shade_status['active_phase'] == 'original_raw_error_fallback'
            else:
                result = await active._async_update_data()
            expected = {'ac'} if enabled else {'ac', 'dc'}
            assert {p.inverter_id for p in active._shadow_archive_pending} == expected
            assert {p.inverter_id for p in result.points} == {'ac', 'dc'}
            exclusions = {'dc': 'active_mtg_baseline_not_raw_shadow_qualified'} if enabled else {}
            assert active.bias_shadow_status.get('excluded_inverters', {}) == exclusions
            active.async_commit_setup()
            events = (await active.export.page())['page']['events']
            issued, = [hydrate_forecast(e, events) for e in events if e['kind'] == 'forecast_issued']
            shadow = issued['payload']['early_bias_shadow']
            assert {p['inverter_id'] for p in shadow['points']} == expected
            assert shadow['status'].get('excluded_inverters', {}) == exclusions
            # The native comparison caller receives the same qualified subset;
            # its daily receipt policy may then retain a missing/partial arm.
            captured = {}
            active._comparison_archive = SimpleNamespace(snapshots=(), capture=lambda arms, **kw: captured.update(arms))
            active._schedule_comparison_save = lambda: None
            active._capture_comparison(result, received_at=NOW)
            assert {p.inverter_id for p in captured['shadow:early_bias']} == expected
            assert captured['adaptive'] == result.points
            assert {row['inverter_id'] for row in active.archive} == {'ac', 'dc'}
        finally:
            await active.async_close()


async def test_native_probatio_dependency_loads_flow_and_three_service_schemas(hass, enable_custom_integrations):
    assert any(requirement.startswith('probatio==') for requirement in requires('homeassistant'))
    assert config_flow.vol is services.vol is vol
    flow = await hass.config_entries.flow.async_init('adaptive_solar', context={'source': 'user'})
    assert flow['type'] == 'form' and isinstance(flow['data_schema'], vol.Schema)
    hass.config_entries.flow.async_abort(flow['flow_id'])
    services.async_register_reference_service(hass, 'review-owner')
    for service in (services.SERVICE, services.RESTORE_SERVICE, services.EXPORT_SERVICE):
        assert hass.services.has_service('adaptive_solar', service)
    for limit in (0, 1001, True):
        with pytest.raises(vol.Invalid):
            services._EXPORT_SCHEMA({'config_entry_id': 'review-owner', 'limit': limit})


def test_corrected_outside_observation_contract_is_rejected_not_clipped_or_trained():
    table = BeamShadeTable()
    result, references, observations = mtg_step(table, raw=1400)
    assert result['irradiance']['status'] == 'corrected_ghi_outside_observation_contract'
    assert result['irradiance']['correction_candidate_w_m2'] > 1600
    assert result['irradiance']['corrected_ghi_w_m2'] is None
    assert not result['decision']['accepted'] and not references
    assert table.to_dict()['inverters'] == {}
    assert [o.ghi_w_m2 for o in observations] == [1400, 1400]


@pytest.mark.parametrize('corrected', [1600., 1600.000001])
def test_mtg_admission_uses_exact_existing_observation_boundary(corrected):
    with patch('custom_components.adaptive_solar.core.shade_learning.corrected_ghi', return_value=(corrected, 'corrected')):
        result, references, _ = mtg_step(BeamShadeTable())
    if corrected == 1600:
        assert result['decision']['accepted'] and references == [1600.]
        assert result['irradiance']['corrected_ghi_w_m2'] == 1600
    else:
        assert not result['decision']['accepted'] and references == []
        assert result['irradiance']['corrected_ghi_w_m2'] is None
    assert result['irradiance']['correction_candidate_w_m2'] == corrected


async def test_corrected_overflow_preserves_raw_forecast_and_records_explicit_rejection(hass):
    active, _ = instance(hass, export=True)
    p1, p2, p3 = physics_seams()
    with freeze_time(NOW, real_asyncio=True), p1, p2, p3:
        put_handoff(hass)
        sources(hass)
        hass.states.async_set('sensor.ghi', '1400', {'unit_of_measurement': 'W/m²'})
        try:
            result = await active._async_update_data()
            assert result.points and active.archive
            assert active._mtg_shading.to_dict()['inverters'] == {}
            assert active.mtg_shade_status['irradiance']['status'] == 'corrected_ghi_outside_observation_contract'
            assert active.mtg_shade_status['learning_phase'] == 'output_raw_control_bounded_fallback'
        finally:
            await active.async_close()


async def test_optional_mtg_failure_keeps_exact_raw_result_and_prior_mtg_tables(hass):
    active, _ = instance(hass, export=True)
    disabled, _ = instance(hass, enabled=False)
    p1, p2, p3 = physics_seams()
    with freeze_time(NOW, real_asyncio=True), p1, p2, p3:
        put_handoff(hass)
        sources(hass)
        before = active._stored_mtg()
        try:
            raw = await disabled._async_update_data()
            def fail_after_partial_work(*args):
                for table in args[7:9]:
                    table.record('dc', 182, 20, NOW, .1, as_of=NOW)
                raise ValueError('private/path/sensor.secret')

            with patch.object(active, '_calculate_mtg', side_effect=fail_after_partial_work):
                result = await active._async_update_data()
            assert result == raw
            assert active._stored_mtg() == before
            assert active.mtg_shade_status['active_phase'] == 'original_raw_error_fallback'
            assert active.mtg_shade_status['error_type'] == 'ValueError'
            assert 'private/path' not in json.dumps(active.mtg_shade_status)
            assert 'sensor.secret' not in json.dumps(active.mtg_shade_status)
            active.async_commit_setup()
            events = (await active.export.page())['page']['events']
            issued = [hydrate_forecast(e, events) for e in events if e['kind'] == 'forecast_issued']
            assert len(issued) == 1
            assert issued[0]['payload']['mtg_shade']['arms'] == {}
            assert issued[0]['payload']['mtg_shade']['active_phase'] == 'original_raw_error_fallback'
            assert 'private/path' not in json.dumps(issued)
            await active._async_update_data()
            assert active.mtg_shade_status['learning_phase'] == 'mtg_corrected'
            assert 'error_type' not in active.mtg_shade_status
        finally:
            await active.async_close()
            await disabled.async_close()


async def test_diagnostics_redacts_mtg_bindings_without_mutating_operational_learning(hass):
    active, entry = instance(hass)
    entry.runtime_data = active
    p1, p2, p3 = physics_seams()
    with freeze_time(NOW, real_asyncio=True), p1, p2, p3:
        put_handoff(hass)
        sources(hass)
        try:
            await active._async_update_data()
            active.learner_status['dc']['nested_detail'] = [{'power_entity_id': 'sensor.nested_private',
                'configuration': {'private': 'do not export'}, 'satellite_path': '/private/input.json', 'count': 1}]
            original = deepcopy(active.learner_status)
            diagnostics = await async_get_config_entry_diagnostics(hass, entry)
            text = json.dumps(diagnostics)
            assert 'sensor.output_power' not in text
            assert 'adaptive_solar_inputs' not in text
            assert 'sensor.nested_private' not in text and '/private/input.json' not in text
            assert diagnostics['learning']['dc']['nested_detail'] == [{'count': 1}]
            assert 'configuration' not in diagnostics['learning']['dc']['mtg_shade']
            assert diagnostics['learning']['dc']['mtg_shade']['learning_phase'] == 'mtg_corrected'
            assert active.learner_status == original
            assert active.learner_status['dc']['mtg_shade']['configuration']['power_entity_id'] == 'sensor.output_power'
        finally:
            await active.async_close()


@pytest.mark.parametrize('alias_root', [False, True])
async def test_native_hass_config_dir_is_only_trusted_alias_root(hass, tmp_path, alias_root):
    root = tmp_path / 'real-config'
    root.mkdir()
    configured = tmp_path / 'config-alias' if alias_root else root
    if alias_root:
        configured.symlink_to(root, target_is_directory=True)
    hass.config.config_dir = str(configured)
    active, _ = instance(hass)
    p1, p2, p3 = physics_seams()
    with freeze_time(NOW, real_asyncio=True), p1, p2, p3:
        path = put_handoff(hass)
        assert str(path).startswith(str(configured))
        sources(hass)
        try:
            await active._async_update_data()
            assert active.mtg_shade_status['irradiance']['status'] == 'corrected'
            assert active._mtg_shading.to_dict()['inverters']
        finally:
            await active.async_close()


@pytest.mark.parametrize('unsafe', ['suffix_symlink', 'file_symlink', 'outside', 'traversal'])
def test_trusted_config_alias_never_authorizes_other_paths(tmp_path, unsafe):
    root = tmp_path / 'real-config'
    root.mkdir()
    alias = tmp_path / 'config-alias'
    alias.symlink_to(root, target_is_directory=True)
    outside = tmp_path / 'outside'
    outside.mkdir()
    original = outside / 'original.json'
    original.write_text(json.dumps(handoff()))
    target = alias / 'adaptive_solar_inputs/mtg.json'
    if unsafe == 'suffix_symlink':
        (root / 'adaptive_solar_inputs').symlink_to(outside, target_is_directory=True)
        target = alias / 'adaptive_solar_inputs/original.json'
    elif unsafe == 'file_symlink':
        target.parent.mkdir()
        target.symlink_to(original)
    elif unsafe == 'outside':
        target = original
    else:
        target = alias / '../outside/original.json'
    before = original.read_bytes()
    assert read_mtg_handoff(str(target), SITE, NOW, str(alias)).status == 'handoff_unavailable_or_invalid'
    assert original.read_bytes() == before


def test_standalone_reader_still_rejects_untrusted_root_alias(tmp_path):
    root = tmp_path / 'real-config'
    (root / 'adaptive_solar_inputs').mkdir(parents=True)
    alias = tmp_path / 'untrusted-alias'
    alias.symlink_to(root, target_is_directory=True)
    path = alias / 'adaptive_solar_inputs/mtg.json'
    path.write_text(json.dumps(handoff()))
    assert read_mtg_handoff(str(path), SITE, NOW).status == 'handoff_unavailable_or_invalid'


async def test_mtg_correction_never_enters_operational_ghi_nowcast_or_other_arms(hass):
    active, _ = instance(hass)
    p1, p2, p3 = physics_seams()
    with freeze_time(NOW, real_asyncio=True), p1, p2, p3:
        put_handoff(hass)
        sources(hass)
        try:
            with patch.object(active.engine, 'forecast', wraps=active.engine.forecast) as forecast:
                await active._async_update_data()
            assert len(forecast.call_args_list) == 4  # Original RAW plus three real arms.
            for call in forecast.call_args_list:
                assert {o.ghi_w_m2 for o in call.kwargs['observations'] if o.ghi_w_m2 is not None} == {800}
            assert active.mtg_shade_status['irradiance']['corrected_ghi_w_m2'] > 800
            # Correction is only in the learning reference, never another
            # gain passed to any forecast. All three arms share raw environment.
            arms = forecast.call_args_list[1:]
            assert all(call.kwargs['learner'] is None for call in arms)
            assert all(all(o.power_w is None for o in call.kwargs['observations']) for call in arms)
        finally:
            await active.async_close()


@pytest.mark.parametrize('failure', ['calculate', 'disk'])
async def test_unexported_evaluation_remains_visible_as_chain_gap(hass, failure):
    from tests.test_shade_capture import configured
    active = configured(hass)
    with freeze_time(NOW, real_asyncio=True):
        try:
            await active._async_update_data()
            active.async_commit_setup()
            await active.export.page()
            before = active.shading.to_dict()
            if failure == 'calculate':
                with patch.object(active.engine, 'forecast', side_effect=ValueError('synthetic forecast failure')):
                    with pytest.raises(ValueError, match='synthetic forecast failure'):
                        await active._async_update_data()
                assert active.shading.to_dict() == before
            else:
                with patch.object(active.export, '_write', side_effect=OSError('synthetic disk failure')):
                    await active._async_update_data()
                    await active.export.page()
            missing_id = active._shade_previous_step_id
            assert active._shade_step_sequence == 2
            await active._async_update_data()
            events = (await active.export.page())['page']['events']
            steps = [hydrate_forecast(e, events)['payload']['shade_learning'] for e in events if e['kind'] == 'forecast_issued']
            assert [s['step_sequence'] for s in steps] == [1, 3]
            assert steps[-1]['previous_step_id'] == missing_id != steps[0]['step_id']
            assert steps[-1]['session_id'] == steps[0]['session_id']
        finally:
            await active.async_close()
