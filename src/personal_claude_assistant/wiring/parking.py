"""Parking wiring: service builder + per-turn tool server (kept out of the busy wiring modules)."""

from __future__ import annotations

import logging

log = logging.getLogger("assistant")


def _make_parking(settings, location=None, driving=None, calendar=None, alert=None):
    """ParkingService when parking.enabled, else None. Zones come from the location service (if on)."""
    cfg = settings.parking
    if not cfg.enabled:
        return None
    from ..location.geocode import ReverseGeocoder
    from ..parking.service import ParkingService
    from ..parking.store import ParkingStore

    geo = ReverseGeocoder(settings.location.nominatim_url)
    if location is None:
        log.warning("parking enabled but location is off: every car disconnect is stored (no saved places)")
    log.info("parking on (ignore radius %s m)", cfg.ignore_radius_m)
    return ParkingService(
        cfg,
        ParkingStore(settings.data_dir / "parking.db", cfg.keep_days),
        location.zones if location is not None else None,
        geo.reverse,
        driving=driving,
        calendar=calendar,
        post=alert,
    )


def _parking_turn_servers(parking, inner, channels, own_key):
    """Chain the per-turn "parking" server (card goes to the turn's chat) onto `inner`."""
    if parking is None:
        return inner
    from ..parking.tools import create_parking_server

    def parking_turn_servers(key: str):
        servers, names = inner(key) if inner else ({}, [])
        channel, chat_id = own_key(key) if own_key else key.partition(":")[::2]
        server, p_names = create_parking_server(parking, channels.get(channel), chat_id)
        return {**servers, "parking": server}, names + p_names

    return parking_turn_servers
