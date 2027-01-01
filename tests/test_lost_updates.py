"""A change made while the slow 5-minute settings read is running must survive it, and restore must lift limits first."""
import importlib.util
import json
import pathlib

import pytest

from custom_components.triad_ams.const import MODE_CONTROL
from tests.test_integration import _eid, _setup


async def _change_during(hass, amp, method, change):
    """Run one poll with a settings read due, and make `change` just before client.`method` reads."""
    entry = await _setup(hass, amp, MODE_CONTROL)
    coordinator = entry.runtime_data
    amp.source[0], amp.volume[0] = 4, 10
    await coordinator.async_refresh()
    real = getattr(coordinator.client, method)

    async def read(*args):
        await change(coordinator)
        return await real(*args)

    setattr(coordinator.client, method, read)
    coordinator._eq_next = 0
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    return entry, coordinator


@pytest.mark.parametrize("method", ["read_eq", "read_peq", "read_input_gains"])
async def test_volume_survives_the_settings_read(hass, amp, method):
    entry, _ = await _change_during(hass, amp, method, lambda c: c.async_set_volume_value(1, 40))
    assert hass.states.get(_eid(hass, entry, 1)).attributes["volume_level"] == 0.4


async def test_room_switched_off_stays_off(hass, amp):
    seen = []
    entry = None

    async def off(coordinator):
        await coordinator.async_turn_off(1)
        coordinator.async_add_listener(lambda: seen.append(coordinator.data[1].source))

    entry, _ = await _change_during(hass, amp, "read_peq", off)
    assert hass.states.get(_eid(hass, entry, 1)).state == "off"
    assert seen and set(seen) == {None}                   # never published as on again


@pytest.mark.parametrize("method", ["read_loudness", "read_peq", "read_limits"])
async def test_tone_survives_the_settings_read(hass, amp, method):
    _, coordinator = await _change_during(hass, amp, method, lambda c: c.async_set_eq(1, "bass", 5))
    assert coordinator.eq[1]["bass"] == 5


async def test_restore_lifts_the_limit_before_the_volume(hass, amp):
    entry = await _setup(hass, amp, MODE_CONTROL)
    coordinator = entry.runtime_data
    amp.source[0], amp.volume[0], amp.max_volume[0] = 4, 60, 90
    await coordinator.async_refresh()
    await coordinator.async_snapshot()
    amp.max_volume[0] = 20
    amp.frames.clear()
    await coordinator.async_restore()
    sets = [f[4] for f in amp.frames if f[5] == 0]
    assert sets.index(0x1F) < sets.index(0x1E)
    assert (amp.volume[0], amp.max_volume[0]) == (60, 90)


async def test_rollback_tool_restores_eq_mono_and_limits(hass, amp, tmp_path, monkeypatch):
    path = pathlib.Path(__file__).parents[1] / "tools" / "triad_rollback.py"
    spec = importlib.util.spec_from_file_location("triad_rollback", path)
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    monkeypatch.setattr(tool, "PORT", amp.port)
    monkeypatch.setattr(tool, "OUTPUTS", range(1, 2))
    amp.peq[(0x25, 0)], amp.peq_freq[(0x21, 0)], amp.peq_q[(0x2A, 0)] = 0x1B, 7, 5
    amp.mono[0], amp.max_volume[0], amp.turn_on_volume[0] = True, 64, 16
    file = tmp_path / "amp.json"
    await hass.async_add_executor_job(tool.snapshot, "127.0.0.1", file)
    saved = json.loads(file.read_text())["1"]
    assert saved["eq_gain"][0] == 1.5 and saved["eq_freq"][1] == "100 Hz" and saved["mono"] is True
    amp.peq[(0x25, 0)], amp.peq_freq[(0x21, 0)], amp.peq_q[(0x2A, 0)] = 0x18, 11, 2
    amp.mono[0], amp.max_volume[0], amp.turn_on_volume[0] = False, 100, 10
    await hass.async_add_executor_job(tool.restore, "127.0.0.1", file)
    assert (amp.peq[(0x25, 0)], amp.peq_freq[(0x21, 0)], amp.peq_q[(0x2A, 0)]) == (0x1B, 7, 5)
    assert (amp.mono[0], amp.max_volume[0], amp.turn_on_volume[0]) == (True, 64, 16)
