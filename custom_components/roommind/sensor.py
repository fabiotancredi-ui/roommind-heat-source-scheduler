"""Sensor platform for RoomMind."""

from __future__ import annotations

from homeassistant.components.sensor import SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, HEAD_OFFSET_MIN_SAMPLES
from .coordinator import RoomMindCoordinator
from .utils.area_utils import rooms_with_area
from .utils.device_utils import get_ac_eids


def _create_room_entities(coordinator: RoomMindCoordinator, area_id: str) -> list[SensorEntity]:
    """Create the standard set of sensor entities for a room."""
    return [
        RoomMindTargetTemperatureSensor(coordinator, area_id),
        RoomMindModeSensor(coordinator, area_id),
    ]


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up RoomMind sensor entities from a config entry."""
    coordinator: RoomMindCoordinator = hass.data[DOMAIN][entry.entry_id]
    store = hass.data[DOMAIN]["store"]

    # Store the callback on the coordinator so dynamic entity creation works
    coordinator.async_add_entities = async_add_entities

    # Create entities for rooms that already exist in the store
    rooms = rooms_with_area(hass, store.get_rooms())
    entities: list[SensorEntity] = []
    for area_id in rooms:
        entities.extend(_create_room_entities(coordinator, area_id))
        coordinator._entity_areas.add(area_id)
        entities.extend(_create_head_offset_entities(coordinator, rooms[area_id]))
    if entities:
        async_add_entities(entities)


class _RoomMindBaseSensor(CoordinatorEntity, SensorEntity):
    """Base class for all RoomMind room sensors."""

    _attr_has_entity_name = True
    # Deprecated (#238): only rooms set up before 2.0 keep them enabled; HA applies this to new registry entries only
    _attr_entity_registry_enabled_default = False
    _data_key: str  # Key in the room state dict (e.g. "current_temp")

    def __init__(
        self,
        coordinator: RoomMindCoordinator,
        area_id: str,
        suffix: str,
        name_label: str,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self._area_id = area_id
        self._attr_unique_id = f"{DOMAIN}_{area_id}_{suffix}"
        self._attr_name = f"{area_id} {name_label}"
        self.entity_id = f"sensor.{DOMAIN}_{area_id}_{suffix}"

    @property
    def native_value(self) -> float | str | None:
        """Return the sensor value from the coordinator data."""
        room = self.coordinator.data.get("rooms", {}).get(self._area_id)
        if room:
            val = room.get(self._data_key)
            return val if isinstance(val, (float, int, str)) else None
        return None


class RoomMindTargetTemperatureSensor(_RoomMindBaseSensor):
    """Sensor showing the target temperature for a RoomMind room."""

    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _data_key = "target_temp"

    def __init__(self, coordinator: RoomMindCoordinator, area_id: str) -> None:
        super().__init__(coordinator, area_id, "target_temp", "Target Temperature")


class RoomMindModeSensor(_RoomMindBaseSensor):
    """Sensor showing the current mode for a RoomMind room."""

    _data_key = "mode"

    def __init__(self, coordinator: RoomMindCoordinator, area_id: str) -> None:
        super().__init__(coordinator, area_id, "mode", "Mode")

    @property
    def native_value(self) -> str | None:
        """Return the current mode, defaulting to 'idle'."""
        room = self.coordinator.data.get("rooms", {}).get(self._area_id)
        if room:
            val = room.get("mode", "idle")
            return str(val) if val is not None else "idle"
        return "idle"


def _offset_info(tracker, entity_id: str, intent: str) -> dict | None:
    """A learned offset (K) with its sample count, or None when never observed."""
    samples = tracker.samples(entity_id, intent)
    if samples <= 0:
        return None
    return {"offset": round(tracker.offset(entity_id, intent), 1), "samples": samples}


class RoomMindHeadOffsetSensor(CoordinatorEntity, SensorEntity):
    """Sensor exposing the learned head offset (heat/cool/idle) of an AC."""

    _attr_has_entity_name = True
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_icon = "mdi:thermometer-chevron-up"

    def __init__(self, coordinator: RoomMindCoordinator, device_eid: str) -> None:
        super().__init__(coordinator)
        self._device_eid = device_eid
        object_id = device_eid.split(".", 1)[-1]
        self._attr_unique_id = f"{DOMAIN}_head_offset_{object_id}"
        self._attr_name = f"Head offset {object_id}"
        self.entity_id = f"sensor.{DOMAIN}_head_offset_{object_id}"

    @property
    def native_value(self) -> float | None:
        """The applied heating offset (K), None until enough readings."""
        tracker = self.coordinator._head_offsets
        if tracker is None or tracker.samples(self._device_eid, "heat") < HEAD_OFFSET_MIN_SAMPLES:
            return None
        return round(tracker.offset(self._device_eid, "heat"), 1)

    @property
    def extra_state_attributes(self) -> dict:
        """The learned offsets per state, with sample counts."""
        tracker = self.coordinator._head_offsets
        if tracker is None:
            return {}
        return {
            "heat": _offset_info(tracker, self._device_eid, "heat"),
            "cool": _offset_info(tracker, self._device_eid, "cool"),
            "idle": _offset_info(tracker, self._device_eid, "idle"),
        }


def _create_head_offset_entities(coordinator: RoomMindCoordinator, room: dict) -> list[SensorEntity]:
    """Create a head-offset sensor for each AC of a room."""
    return [RoomMindHeadOffsetSensor(coordinator, eid) for eid in get_ac_eids(room.get("devices", []))]
