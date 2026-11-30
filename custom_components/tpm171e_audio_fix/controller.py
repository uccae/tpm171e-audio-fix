"""Schedule checks from power, ADB transport and interval events."""

import asyncio
from datetime import datetime, timedelta
from time import monotonic

from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.helpers.storage import Store
from homeassistant.util.dt import parse_datetime, utcnow

from .adb import AdbError
from .audio import Action, Ambiguous, AudioFix, Inactive, RecoveryRequired, Unsupported
from .connection import android_entry, connection_for
from .const import ADB_ENTITY, AUTO, DEFAULT_INTERVAL, DOMAIN, INTERVAL, POWER_ENTITY

SETTLE = 8
MIN_GAP = 25
TRACK_BACKOFF = (0, 10, 30, 90)
ON_STATES = {"on", "playing", "paused", "buffering", "idle"}


class Controller:
    def __init__(self, hass, entry, server):
        self.hass = hass
        self.entry = entry
        self.server = server
        self.fix = AudioFix(server)
        self.signal = f"{DOMAIN}_{entry.entry_id}"
        self.power_entity = entry.data[POWER_ENTITY]
        self.store = Store(hass, 1, self.signal)
        self.last_fixed: datetime | None = None
        self.restorations = 0
        self.status = "waiting"
        self.reading = None
        self._online = None
        self._stopped = False
        self._started = False
        self._last_started = -MIN_GAP
        self._cancel_timer = None
        self._cancel_period = None
        self._cancel_power = None
        self._cancel_start = None
        self._tracker = None
        self._active = None
        self._followup = False

    @property
    def auto(self):
        return self.entry.options.get(AUTO, False)

    @property
    def interval(self):
        return self.entry.options.get(INTERVAL, DEFAULT_INTERVAL)

    def _awake(self, state=None):
        if state is None:
            state = self.hass.states.get(self.power_entity)
        if state is None or state.state not in ON_STATES:
            return False
        # AndroidTV reports standby as idle. A separate power sensor can
        # distinguish those states; otherwise only positive activity qualifies.
        return (
            state.state != "idle" or android_entry(self.hass, self.power_entity) is None
        )

    async def async_load(self):
        data = await self.store.async_load() or {}
        if data.get("last_fixed"):
            self.last_fixed = parse_datetime(data["last_fixed"])
        self.restorations = data.get("restorations", 0)
        if data.get("recovery_required"):
            self.fix.recovery_required = True
            self.status = "recovery_required"

    async def _save(self):
        await self.store.async_save(
            {
                "last_fixed": self.last_fixed.isoformat() if self.last_fixed else None,
                "restorations": self.restorations,
                "recovery_required": self.fix.recovery_required,
            }
        )

    @callback
    def notify(self):
        async_dispatcher_send(self.hass, self.signal)

    @callback
    def update_options(self, **updates):
        options = {**self.entry.options, **updates}
        if options != self.entry.options:
            self.hass.config_entries.async_update_entry(self.entry, options=options)
            self.notify()

    @callback
    def _inactive(self, status):
        if self.fix.recovery_required:
            status = "recovery_required"
        if self.status != status or self.reading is not None:
            self.status = status
            self.reading = None
            self.notify()

    @callback
    def _setup_period(self):
        if self._cancel_period:
            self._cancel_period()
        self._cancel_period = async_track_time_interval(
            self.hass, self._periodic, timedelta(minutes=self.interval)
        )

    @callback
    def _periodic(self, _now):
        self._ensure_tracker()
        self.schedule()

    async def async_options_updated(self, hass, entry):
        if self._started and not self._stopped:
            self._setup_period()
            self.notify()

    @callback
    def start(self):
        if self.hass.is_running:
            self._start()
        else:
            self._cancel_start = self.hass.bus.async_listen_once(
                EVENT_HOMEASSISTANT_STARTED, self._start
            )

    @callback
    def _start(self, _event=None):
        self._cancel_start = None
        if self._stopped:
            return
        self._started = True
        self._cancel_power = async_track_state_change_event(
            self.hass, [self.power_entity], self._power_changed
        )
        self._setup_period()
        self._ensure_tracker()
        self.schedule()

    @callback
    def _power_changed(self, event):
        old, new = event.data["old_state"], event.data["new_state"]
        if new is None or not self._awake(new):
            if self._cancel_timer:
                self._cancel_timer()
                self._cancel_timer = None
            self._followup = False
            self._inactive(
                "sleeping"
                if new and new.state not in ("unknown", "unavailable")
                else "offline"
            )
        elif old is None or not self._awake(old):
            self._ensure_tracker()
            self.schedule()

    @callback
    def _ensure_tracker(self):
        if not self._stopped and (self._tracker is None or self._tracker.done()):
            self._tracker = self.entry.async_create_background_task(
                self.hass, self._track(), "TPM171E ADB events", eager_start=False
            )

    async def _track(self):
        # Reconnect to the server cheaply and finitely. No TV or CLI query
        # is sent here. A wake or periodic event can start a new subscription.
        for delay in TRACK_BACKOFF:
            if delay:
                await asyncio.sleep(delay)
            try:
                async for online in self.server.track():
                    previous, self._online = self._online, online
                    if online and previous is not True:
                        self.schedule()
                    elif not online and self._awake():
                        self._inactive("offline")
            except (AdbError, TimeoutError):
                self._online = None
                if self._awake():
                    self._inactive("offline")

    @callback
    def schedule(self):
        if self._stopped or self.fix.recovery_required:
            return
        if not self._awake():
            self._inactive("sleeping")
            return
        if self._active is not None and not self._active.done():
            self._followup = True
            return
        if self._cancel_timer is None:
            delay = max(SETTLE, self._last_started + MIN_GAP - monotonic())
            self._cancel_timer = async_call_later(self.hass, delay, self._run_scheduled)

    @callback
    def _run_scheduled(self, _now):
        self._cancel_timer = None
        if self._stopped or not self._awake() or self.fix.recovery_required:
            return
        if self._active is not None and not self._active.done():
            self._followup = True
            return
        self._start_operation(
            Action.APPLY if self.auto else Action.CHECK, automatic=True
        )

    @callback
    def _start_operation(self, action, *, automatic):
        self._last_started = monotonic()
        if self._cancel_timer:
            self._cancel_timer()
            self._cancel_timer = None
        self._active = self.entry.async_create_background_task(
            self.hass,
            self._operate(action, automatic=automatic),
            "TPM171E audio check",
            eager_start=False,
        )
        return self._active

    async def async_run(self, action):
        if action == Action.ROLLBACK:
            self.update_options(**{AUTO: False})
        if self._stopped or not self._awake():
            raise self._error("tv_asleep")
        if self._active is not None and not self._active.done():
            raise self._error("busy")
        return await self._start_operation(action, automatic=False)

    def _error(self, key):
        return HomeAssistantError(translation_domain=DOMAIN, translation_key=key)

    async def _operate(self, action, *, automatic):
        recovery_at_start = self.fix.recovery_required
        try:
            try:
                if connection_for(self.hass, self.entry.data) != self.server:
                    raise ValueError("connection_changed")
            except ValueError:
                self._inactive("connection_changed")
                if not automatic:
                    raise self._error("connection_changed") from None
                return
            if (
                self.entry.data.get(ADB_ENTITY) is None
                and self._online is not True
                and (await self.server.device_state()) is None
            ):
                await self.server.connect()
            if not self._awake():
                self._inactive("sleeping")
                return
            result = await self.fix.run(
                action,
                may_check=self._awake,
                may_write=lambda: (
                    self._awake() and not self._stopped and (not automatic or self.auto)
                ),
            )
            if result.wrote and action == Action.APPLY:
                self.last_fixed = utcnow()
                if automatic:
                    self.restorations += 1
                await self._save()
            if self._online is False:
                self._inactive("offline")
            elif self._awake():
                self.reading = result.reading
                self.status = result.reading.status
                self.notify()
            else:
                self._inactive("sleeping")
            if not automatic and (
                result.reading.status == "unknown"
                or action != Action.CHECK
                and result.reading.status == "other_path"
            ):
                raise self._error(result.reading.status)
            return result
        except (
            RecoveryRequired,
            Unsupported,
            Ambiguous,
            AdbError,
            TimeoutError,
        ) as err:
            status = {
                RecoveryRequired: "recovery_required",
                Unsupported: "unsupported",
                Ambiguous: "unknown",
                Inactive: "sleeping",
                AdbError: "offline",
                TimeoutError: "offline",
            }[type(err)]
            self._inactive(status)
            if not automatic:
                raise self._error(
                    "tv_asleep" if status == "sleeping" else status
                ) from None
        finally:
            try:
                if self.fix.recovery_required != recovery_at_start:
                    await self._save()
            finally:
                self._active = None
                if self._followup:
                    self._followup = False
                    self.schedule()

    async def async_shutdown(self, _event):
        await self.async_stop()

    async def async_stop(self):
        self._stopped = True
        for cancel in (
            self._cancel_timer,
            self._cancel_period,
            self._cancel_power,
            self._cancel_start,
        ):
            if cancel:
                cancel()
        tasks = [task for task in (self._tracker, self._active) if task is not None]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
