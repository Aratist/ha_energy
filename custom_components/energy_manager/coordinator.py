"""Coordinateur : lit les mesures, exécute le moteur et pilote les équipements."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
import logging
from typing import Any

from homeassistant.components.climate import (
    ATTR_CURRENT_TEMPERATURE,
    ATTR_FAN_MODE,
    ATTR_FAN_MODES,
    ATTR_HVAC_ACTION,
    ATTR_HVAC_MODE,
    ATTR_HVAC_MODES,
    ATTR_MAX_TEMP,
    ATTR_MIN_TEMP,
    DOMAIN as CLIMATE_DOMAIN,
    SERVICE_SET_FAN_MODE,
    SERVICE_SET_HVAC_MODE,
    SERVICE_SET_TEMPERATURE,
    HVACAction,
    HVACMode,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_TEMPERATURE,
    ATTR_UNIT_OF_MEASUREMENT,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_IDLE,
    STATE_OFF,
    STATE_ON,
    STATE_STANDBY,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    UnitOfPower,
)
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from .const import (
    APP_ENTITY,
    APP_KEY,
    APP_NAME,
    APP_POWER,
    APP_POWER_SENSOR,
    AUTO_MASTER,
    CONF_APPLIANCES,
    CONF_BASELINE,
    CONF_CLIMATE,
    CONF_CLIMATE_AUTO_START,
    CONF_CLIMATE_POWER,
    CONF_CLIMATE_POWER_SENSOR,
    CONF_FORECAST_FACTOR,
    CONF_GRID_IMPORT_ONLY,
    CONF_GRID_INVERT,
    CONF_GRID_POWER,
    CONF_HOUSE_POWER,
    CONF_INDOOR_TEMP,
    CONF_MARGIN,
    CONF_MAX_IMPORT,
    CONF_MIN_OFF,
    CONF_MIN_ON,
    CONF_OFFPEAK_ENABLED,
    CONF_OFFPEAK_END,
    CONF_OFFPEAK_START,
    CONF_POOL_HOURS,
    CONF_POOL_MAX_HOURS,
    CONF_POOL_MIN_HOURS,
    CONF_POOL_NOMINAL,
    CONF_POOL_POWER,
    CONF_POOL_SWITCH,
    CONF_POOL_TEMP,
    CONF_POOL_WINTER_HOURS,
    CONF_PRICE_EXPORT,
    CONF_PRICE_OFFPEAK,
    CONF_PRICE_OFFPEAK_SENSOR,
    CONF_PRICE_PEAK,
    CONF_PRICE_PEAK_SENSOR,
    CONF_PV_FORECAST_TOMORROW,
    CONF_SOLAR_POWER,
    CONF_SUMMER_MAX,
    CONF_SUMMER_MIN,
    CONF_WH_FORECAST_SKIP_KWH,
    CONF_WH_MIN_HOURS,
    CONF_WH_NOMINAL,
    CONF_WH_POWER,
    CONF_WH_SWITCH,
    CONF_WINTER_MAX,
    CONF_WINTER_MIN,
    DEFAULTS,
    DOMAIN,
    GRID_IMPORT_THRESHOLD,
    LOAD_CLIMATE,
    LOAD_POOL,
    LOAD_WATER_HEATER,
    LOADS,
    PV_STALE_AFTER,
    UPDATE_INTERVAL,
    WH_IDLE_DELAY,
    WH_IDLE_POWER,
)
from .engine import (
    CLIMATE_KEEP_FRACTION,
    CLIMATE_MIN_OFF,
    CLIMATE_MIN_ON,
    CLIMATE_START_FRACTION,
    PERIODS,
    PRIORITY,
    REASON_COMFORT,
    REASON_INACTIVE,
    REASON_MANUAL,
    REASON_SURPLUS,
    SEASON_AUTO,
    SEASON_WINTER,
    Appliance,
    Decision,
    Load,
    Tariff,
    available_power,
    clamp,
    climate_boost_done,
    cycle_bounds,
    decide,
    deduced_power,
    estimate_consumption,
    import_only_grid_power,
    in_window,
    period_start,
    remembered_unmeasured,
    is_stale,
    unmeasured_power,
    night_skip_threshold,
    pool_required_hours,
    season_for,
    skip_night_heating,
)

_LOGGER = logging.getLogger(__name__)

STORAGE_VERSION = 1
# Délai laissé à la clim pour refléter un allumage demandé par le gestionnaire.
CLIMATE_SETTLE_S = 120
# Délai laissé à une prise pour mesurer la puissance après un allumage.
SWITCH_SETTLE_S = 90
# Au-delà de ce multiple de sa puissance de boost, ce que le compteur voit en
# plus n'est pas la clim mais un appareil sans capteur (four, plaques…).
CLIMATE_POWER_CAP = 2.0
SWITCH_CONF = {LOAD_WATER_HEATER: CONF_WH_SWITCH, LOAD_POOL: CONF_POOL_SWITCH}
LOAD_CONF = {**SWITCH_CONF, LOAD_CLIMATE: CONF_CLIMATE}
ACTIVE_ACTIONS = (HVACAction.HEATING, HVACAction.COOLING)
DAY_KEYS = ("import_kwh", "export_kwh", "self_kwh", "cost", "savings")

type EnergyManagerConfigEntry = ConfigEntry[EnergyManagerCoordinator]


@dataclass
class EnergyData:
    """Instantané publié aux entités."""

    production: float | None = None
    production_stale: bool = False
    consumption: float | None = None
    consumption_estimated: bool = False
    unmeasured: float = 0.0  # W d'appareils sans capteur, déduits du compteur
    appliances_power: float = 0.0
    appliance_power: dict[str, float] = field(default_factory=dict)
    grid_power: float | None = None
    grid_estimated: bool = False
    available_power: float | None = None
    in_offpeak: bool = False
    price: float = 0.0
    rentable_fraction: float = 0.0
    season: str = SEASON_WINTER
    indoor_temperature: float | None = None
    decisions: dict[str, Decision] = field(default_factory=dict)
    runtime_s: dict[str, float] = field(default_factory=dict)
    required_s: dict[str, float] = field(default_factory=dict)
    cycle_start: datetime | None = None  # début du cycle journalier
    day: dict[str, float] = field(default_factory=dict)
    savings: dict[str, float] = field(default_factory=dict)  # € par période
    savings_start: dict[str, str] = field(default_factory=dict)  # début (ISO)
    wh_night: dict[str, Any] = field(default_factory=dict)


class EnergyManagerCoordinator(DataUpdateCoordinator[EnergyData]):
    """Boucle de régulation exécutée toutes les UPDATE_INTERVAL."""

    config_entry: EnergyManagerConfigEntry

    def __init__(self, hass: HomeAssistant, entry: EnergyManagerConfigEntry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=UPDATE_INTERVAL,
        )
        self.conf: dict[str, Any] = {**DEFAULTS, **(entry.options or entry.data)}
        self._store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}"
        )
        self._state: dict[str, Any] = {
            "cycle": None,
            "runtime": {},
            "done": {},
            "day": dict.fromkeys(DAY_KEYS, 0.0),
            # Économie solaire cumulée par semaine / mois / année civile, et
            # date de début (ISO) de la période en cours pour chacune.
            "savings": dict.fromkeys(PERIODS, 0.0),
            "savings_start": dict.fromkeys(PERIODS),
            "climate_base": None,
            "climate_target": None,
            # Clim allumée par le gestionnaire (elle était éteinte) ; et cycle
            # pendant lequel l'allumage automatique est suspendu (arrêt manuel).
            "climate_started": False,
            "climate_no_start": None,
            "season": SEASON_AUTO,
            "auto": {AUTO_MASTER: True, **dict.fromkeys(LOADS, True)},
        }
        self._observed: dict[str, tuple[bool, datetime]] = {}
        self._last_tick: datetime | None = None
        self._wh_idle_since: datetime | None = None
        # (instant, W) des appareils sans capteur vus tant que le compteur mesurait.
        self._unmeasured_seen: list[tuple[float, float]] = []

    @property
    def configured_loads(self) -> list[str]:
        """Charges renseignées dans la configuration."""
        return [key for key in LOADS if self.conf.get(LOAD_CONF[key])]

    @property
    def appliances(self) -> list[dict[str, Any]]:
        return self.conf.get(CONF_APPLIANCES) or []

    async def async_load(self) -> None:
        """Recharge compteurs et consigne d'origine après un redémarrage."""
        if (stored := await self._store.async_load()) is not None:
            self._state["auto"].update(stored.pop("auto", {}))
            self._state["day"].update(stored.pop("day", {}))
            self._state["savings"].update(stored.pop("savings", {}))
            self._state["savings_start"].update(stored.pop("savings_start", {}))
            self._state.update(stored)
        # Stockage ancien ou période révolue pendant l'arrêt : on repart de 0.
        self._roll_savings(dt_util.now().date())

    @property
    def auto(self) -> dict[str, bool]:
        """Pilotage automatique : global (AUTO_MASTER) et par charge."""
        return self._state["auto"]

    async def async_set_auto(self, key: str, enabled: bool) -> None:
        """Active/désactive le pilotage automatique, puis réévalue aussitôt."""
        self.auto[key] = enabled
        self._store.async_delay_save(lambda: self._state, 1)
        await self.async_request_refresh()

    @property
    def season_mode(self) -> str:
        return self._state["season"]

    async def async_set_season(self, mode: str) -> None:
        self._state["season"] = mode
        self._store.async_delay_save(lambda: self._state, 1)
        await self.async_request_refresh()

    async def async_stop(self) -> None:
        """Rend la main proprement : restaure la consigne clim et sauvegarde."""
        if self._state["climate_target"] is not None:
            await self._set_climate_boost(False, self._climate_state())
        await self._store.async_save(self._state)

    async def _async_update_data(self) -> EnergyData:
        conf = self.conf
        now = dt_util.now()
        offpeak_start = _parse_time(conf[CONF_OFFPEAK_START])
        offpeak_end = _parse_time(conf[CONF_OFFPEAK_END])

        # Le cycle journalier se termine à la fin des heures creuses, pour que
        # le rattrapage nocturne complète la journée solaire qui précède.
        cycle_start, cycle_end = cycle_bounds(now, offpeak_end)
        if self._state["cycle"] != cycle_start.isoformat():
            self._state.update(
                cycle=cycle_start.isoformat(),
                runtime={},
                done={},
                day=dict.fromkeys(DAY_KEYS, 0.0),
            )
            self._wh_idle_since = None

        elapsed = 0.0
        if self._last_tick is not None:
            elapsed = min(max(0.0, _seconds_between(self._last_tick, now)), 300.0)
        self._last_tick = now

        tariff = self._tariff()
        data = EnergyData(
            in_offpeak=conf[CONF_OFFPEAK_ENABLED]
            and in_window(now.time(), offpeak_start, offpeak_end),
            rentable_fraction=tariff.rentable_fraction,
            season=season_for(now.month, self.season_mode),
            cycle_start=cycle_start,
            day=dict(self._state["day"]),
        )
        data.price = tariff.price(data.in_offpeak)

        # --- Mesures -----------------------------------------------------
        if conf.get(CONF_SOLAR_POWER):
            state = self._state_of(conf[CONF_SOLAR_POWER])
            age = (
                None
                if state is None
                else (dt_util.utcnow() - state.last_reported).total_seconds()
            )
            data.production_stale = is_stale(age, PV_STALE_AFTER.total_seconds())
            # PV périmé : production inconnue (None) ; les calculs la traitent
            # comme nulle (prudence : aucun nouveau démarrage solaire).
            data.production = (
                None
                if data.production_stale
                else self._read_power(conf[CONF_SOLAR_POWER])
            )
        appliances = self._appliances()
        data.appliance_power = {a.key: a.power for a in appliances}
        # Mesure brute du compteur : « réelle » si elle dit vraiment ce que la
        # maison échange (un compteur « soutirage seul » ne dit rien sous son seuil).
        raw_grid = self._grid_power()
        real_grid = (
            raw_grid
            if raw_grid is not None
            and (not conf[CONF_GRID_IMPORT_ONLY] or raw_grid > GRID_IMPORT_THRESHOLD)
            else None
        )

        # --- Charges pilotées --------------------------------------------
        loads: dict[str, Load] = {}
        managed_consumption = 0.0
        if conf.get(CONF_WH_SWITCH):
            if load := self._water_heater_load(now, elapsed, data):
                loads[LOAD_WATER_HEATER] = load
                managed_consumption += load.current_power
        if conf.get(CONF_POOL_SWITCH):
            if load := self._pool_load(now, elapsed, data):
                loads[LOAD_POOL] = load
                managed_consumption += load.current_power
        if conf.get(CONF_CLIMATE):
            # Reste de la maison, pour déduire du compteur la puissance de la clim.
            other = None
            if not conf.get(CONF_HOUSE_POWER):
                other = (
                    conf[CONF_BASELINE]
                    + sum(data.appliance_power.values())
                    + managed_consumption
                )
            climate_power, load = self._climate_load(now, data, real_grid, other)
            managed_consumption += climate_power
            if load:
                loads[LOAD_CLIMATE] = load

        data.appliances_power = sum(data.appliance_power.values()) + managed_consumption

        data.consumption = self._read_power(conf.get(CONF_HOUSE_POWER))
        if data.consumption is None:
            data.consumption = estimate_consumption(conf[CONF_BASELINE], appliances)
            data.consumption += managed_consumption
            data.consumption_estimated = True

        data.grid_power = raw_grid
        if (
            data.consumption_estimated
            and raw_grid is not None
            and conf[CONF_GRID_IMPORT_ONLY]
            and real_grid is None
        ):
            # Compteur retombé à 0 : il ne dit plus ce que la maison consomme.
            # Un appareil sans capteur vu juste avant tourne sans doute encore ;
            # sans cela le surplus serait surestimé et une charge redémarrerait
            # pour rien. Sans soutirage, la maison ne dépasse pas la production.
            held = remembered_unmeasured(self._unmeasured_seen, now.timestamp())
            data.unmeasured = max(
                0.0, min(held, (data.production or 0.0) - data.consumption)
            )
            data.consumption += data.unmeasured
        if data.grid_power is not None and conf[CONF_GRID_IMPORT_ONLY]:
            data.grid_power, data.grid_estimated = import_only_grid_power(
                data.grid_power,
                data.consumption,
                data.production or 0.0,
                GRID_IMPORT_THRESHOLD,
            )
        if data.grid_power is None:
            data.grid_power = data.consumption - (data.production or 0.0)
            data.grid_estimated = True
        elif data.consumption_estimated and not data.grid_estimated:
            # Soutirage réel supérieur à l'estimation : des appareils sans
            # capteur tournent (voiture, plaques, four…). On les ajoute.
            data.unmeasured = unmeasured_power(
                data.consumption, data.grid_power, data.production or 0.0
            )
            data.consumption += data.unmeasured
            self._unmeasured_seen.append((now.timestamp(), data.unmeasured))
            del self._unmeasured_seen[:-40]

        # --- Décision ----------------------------------------------------
        managed: list[Load] = []
        for key in PRIORITY[data.season]:
            if key not in self.configured_loads:
                continue
            load = loads.get(key)
            if load is None:
                data.decisions.setdefault(key, Decision(False, REASON_INACTIVE))
            elif not (self.auto[AUTO_MASTER] and self.auto[key]):
                data.decisions[key] = Decision(load.is_on, REASON_MANUAL)
            else:
                managed.append(load)

        data.available_power = available_power(
            data.grid_power,
            managed,
            None if data.production_stale else data.production,
        )
        data.decisions.update(
            decide(
                managed,
                data.available_power,
                in_offpeak=data.in_offpeak,
                seconds_left_in_cycle=_seconds_between(now, cycle_end),
                rentable_fraction=tariff.rentable_fraction,
                margin=conf[CONF_MARGIN],
                max_import=conf[CONF_MAX_IMPORT],
            )
        )

        for load in managed:
            decision = data.decisions[load.key]
            if decision.on != load.is_on and await self._apply(load.key, decision.on):
                self._observed[load.key] = (decision.on, now)

        await self._enforce_comfort(data, LOAD_CLIMATE in {l.key for l in managed})

        # --- Bilan du jour -----------------------------------------------
        self._account(now, elapsed, data, tariff)
        data.day = dict(self._state["day"])
        data.savings = dict(self._state["savings"])
        data.savings_start = dict(self._state["savings_start"])

        # Délai plus court que l'intervalle de mise à jour : chaque appel annule
        # le minuteur précédent, un délai de 30 s ne s'écoulerait jamais.
        self._store.async_delay_save(lambda: self._state, 10)
        return data

    # --- Mesures -----------------------------------------------------------

    def _state_of(self, entity_id: str | None) -> State | None:
        if not entity_id:
            return None
        state = self.hass.states.get(entity_id)
        if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            return None
        return state

    def _read_float(self, entity_id: str | None) -> float | None:
        state = self._state_of(entity_id)
        if state is None:
            return None
        try:
            return float(state.state)
        except ValueError:
            return None

    def _read_power(self, entity_id: str | None) -> float | None:
        """Lit un capteur de puissance et le convertit en W."""
        state = self._state_of(entity_id)
        value = self._read_float(entity_id)
        if state is None or value is None:
            return None
        if state.attributes.get(ATTR_UNIT_OF_MEASUREMENT) == UnitOfPower.KILO_WATT:
            value *= 1000
        return value

    def _tariff(self) -> Tariff:
        """Prix du moment : capteurs (Tempo…) s'ils sont renseignés, sinon fixes."""
        conf = self.conf
        peak = self._read_float(conf.get(CONF_PRICE_PEAK_SENSOR))
        offpeak = self._read_float(conf.get(CONF_PRICE_OFFPEAK_SENSOR))
        return Tariff(
            peak=conf[CONF_PRICE_PEAK] if peak is None else peak,
            offpeak=conf[CONF_PRICE_OFFPEAK] if offpeak is None else offpeak,
            export=conf[CONF_PRICE_EXPORT],
        )

    def _grid_power(self) -> float | None:
        """Puissance réseau mesurée (> 0 = import), None si indisponible."""
        conf = self.conf
        if not conf.get(CONF_GRID_POWER):
            return None
        value = self._read_power(conf[CONF_GRID_POWER])
        if value is not None and conf[CONF_GRID_INVERT]:
            value = -value
        return value

    def _is_active(self, state: State | None) -> bool | None:
        """Un appareil consomme-t-il ? None si on ne peut pas le savoir."""
        if state is None:
            return None
        if state.domain == CLIMATE_DOMAIN:
            if (action := state.attributes.get(ATTR_HVAC_ACTION)) is not None:
                return action in ACTIVE_ACTIONS
            return state.state != STATE_OFF
        # Lecteur en lecture ou en pause, chauffe-eau en mode eco/electric… :
        # tout état autre qu'éteint ou en veille consomme.
        return state.state not in (STATE_OFF, STATE_STANDBY, STATE_IDLE)

    def _appliances(self) -> list[Appliance]:
        result = []
        for app in self.appliances:
            result.append(
                Appliance(
                    key=app[APP_KEY],
                    name=app[APP_NAME],
                    nominal=float(app.get(APP_POWER) or 0),
                    is_on=self._is_active(self._state_of(app.get(APP_ENTITY))),
                    measured=self._read_power(app.get(APP_POWER_SENSOR)),
                )
            )
        return result

    def _since_change(self, key: str, is_on: bool, now: datetime) -> float:
        """Secondes depuis le dernier changement d'état observé."""
        previous = self._observed.get(key)
        if previous is None:
            # Premier passage : on n'impose pas d'anti court-cycle.
            self._observed[key] = (is_on, now - timedelta(days=1))
        elif previous[0] != is_on:
            self._observed[key] = (is_on, now)
        return _seconds_between(self._observed[key][1], now)

    def _switch_load(
        self, key: str, now: datetime, nominal: float, power_conf: str
    ) -> tuple[Load, float | None] | None:
        state = self._state_of(self.conf[SWITCH_CONF[key]])
        if state is None:
            return None
        is_on = state.state == STATE_ON
        measured = self._read_power(self.conf.get(power_conf))
        # Puissance réelle apprise à la dernière chauffe : un ballon de 2,5 kW
        # déclaré à 2 kW démarrerait avec trop peu de soleil.
        learned = self._state.setdefault("nominal", {})
        if is_on and measured is not None and measured > nominal / 2:
            learned[key] = round(measured)
        nominal = learned.get(key, nominal)
        since = self._since_change(key, is_on, now)
        current = (measured if measured is not None else nominal) if is_on else 0.0
        if is_on and since < SWITCH_SETTLE_S:
            # La prise vient d'être allumée, sa mesure n'a pas encore suivi :
            # on réserve sa puissance pour ne rien démarrer d'autre dessus.
            current = max(current, nominal)
        load = Load(
            key=key,
            nominal_power=nominal,
            current_power=current,
            is_on=is_on,
            seconds_since_change=since,
            min_on_s=self.conf[CONF_MIN_ON] * 60,
            min_off_s=self.conf[CONF_MIN_OFF] * 60,
        )
        return load, measured

    def _add_runtime(self, key: str, seconds: float) -> float:
        runtime = self._state["runtime"].get(key, 0.0) + seconds
        self._state["runtime"][key] = runtime
        return runtime

    def _water_heater_load(
        self, now: datetime, elapsed: float, data: EnergyData
    ) -> Load | None:
        result = self._switch_load(
            LOAD_WATER_HEATER, now, self.conf[CONF_WH_NOMINAL], CONF_WH_POWER
        )
        if result is None:
            return None
        load, measured = result
        heating = load.is_on and (measured is None or measured > WH_IDLE_POWER)
        runtime = self._add_runtime(LOAD_WATER_HEATER, elapsed if heating else 0.0)

        # Alimenté mais ne consomme plus : le thermostat a coupé, ballon chaud.
        if load.is_on and measured is not None and measured <= WH_IDLE_POWER:
            self._wh_idle_since = self._wh_idle_since or now
            if _seconds_between(self._wh_idle_since, now) >= WH_IDLE_DELAY.total_seconds():
                self._state["done"][LOAD_WATER_HEATER] = True
        else:
            self._wh_idle_since = None

        required = self.conf[CONF_WH_MIN_HOURS] * 3600
        # En heures creuses, un ballon jugé chaud a pu être vidé depuis (douches
        # du soir) : on laisse le thermostat décider, il ne chauffe pas pour rien.
        done = self._state["done"].get(LOAD_WATER_HEATER, False)
        load.done = done and not data.in_offpeak
        load.remaining_s = 0.0 if load.done else max(0.0, required - runtime)
        if data.in_offpeak and self._skip_night(now, load.remaining_s > 0, data.season):
            # Nuit sautée : pas de rattrapage, la chauffe attend le soleil.
            load.remaining_s = 0.0
        data.wh_night = dict(self._state.get("wh_night") or {})
        data.runtime_s[LOAD_WATER_HEATER] = runtime
        data.required_s[LOAD_WATER_HEATER] = required
        return load

    def _skip_night(self, now: datetime, needed: bool, season: str) -> bool:
        """Décision prise une fois par nuit (au début des heures creuses), puis
        conservée et sauvegardée jusqu'au cycle suivant."""
        night = self._state.get("wh_night")
        if not night or night.get("cycle") != self._state["cycle"]:
            forecast = self._read_float(self.conf.get(CONF_PV_FORECAST_TOMORROW))
            threshold = night_skip_threshold(
                self.conf[CONF_WH_FORECAST_SKIP_KWH],
                winter=season == SEASON_WINTER and LOAD_CLIMATE in self.configured_loads,
                climate_boost_w=self.conf[CONF_CLIMATE_POWER],
            )
            # Décision prise après minuit (redémarrage…) : « demain » désigne
            # alors le jour suivant ; par prudence on ne saute pas.
            skip = now.hour >= 12 and skip_night_heating(
                forecast,
                self.conf[CONF_FORECAST_FACTOR],
                threshold,
                skipped_previous_night=self._state.get("wh_skipped_last", False),
                needed=needed,
            )
            self._state["wh_night"] = {
                "cycle": self._state["cycle"],
                "skip": skip,
                "forecast_kwh": forecast,
                "threshold_kwh": threshold,
                "corrected_kwh": None
                if forecast is None
                else round(forecast * self.conf[CONF_FORECAST_FACTOR], 2),
            }
            self._state["wh_skipped_last"] = skip
        return self._state["wh_night"]["skip"]

    def _pool_load(self, now: datetime, elapsed: float, data: EnergyData) -> Load | None:
        result = self._switch_load(
            LOAD_POOL, now, self.conf[CONF_POOL_NOMINAL], CONF_POOL_POWER
        )
        if result is None:
            return None
        load, _ = result
        runtime = self._add_runtime(LOAD_POOL, elapsed if load.is_on else 0.0)
        required = 3600 * pool_required_hours(
            self._read_float(self.conf.get(CONF_POOL_TEMP)),
            self.conf[CONF_POOL_WINTER_HOURS]
            if data.season == SEASON_WINTER
            else self.conf[CONF_POOL_HOURS],
            self.conf[CONF_POOL_MIN_HOURS],
            self.conf[CONF_POOL_MAX_HOURS],
        )
        load.remaining_s = max(0.0, required - runtime)
        load.done = load.remaining_s == 0
        data.runtime_s[LOAD_POOL] = runtime
        data.required_s[LOAD_POOL] = required
        return load

    # --- Clim / chauffage --------------------------------------------------

    def _climate_state(self) -> State | None:
        return self._state_of(self.conf[CONF_CLIMATE])

    def _comfort_band(self, season: str) -> tuple[float, float]:
        conf = self.conf
        if season == SEASON_WINTER:
            return conf[CONF_WINTER_MIN], conf[CONF_WINTER_MAX]
        return conf[CONF_SUMMER_MIN], conf[CONF_SUMMER_MAX]

    def _climate_mode_ok(self, state: State, season: str) -> bool:
        """En hiver on ne pilote que le chauffage, en été que la clim."""
        expected = HVACMode.HEAT if season == SEASON_WINTER else HVACMode.COOL
        return state.state == expected

    def _indoor_temperature(self, state: State | None) -> float | None:
        if (value := self._read_float(self.conf.get(CONF_INDOOR_TEMP))) is not None:
            return value
        if state is None:
            return None
        try:
            return float(state.attributes[ATTR_CURRENT_TEMPERATURE])
        except (KeyError, TypeError, ValueError):
            return None

    def _climate_load(
        self,
        now: datetime,
        data: EnergyData,
        real_grid: float | None = None,
        other: float | None = None,
    ) -> tuple[float, Load | None]:
        """Retourne (puissance consommée actuellement, charge « boost » ou None).

        Le boost est vu comme une charge on/off : consigne portée au bout de la
        bande de confort tant que le solaire le couvre.
        """
        state = self._climate_state()
        measured = self._read_power(self.conf.get(CONF_CLIMATE_POWER_SENSOR))
        nominal = self.conf[CONF_CLIMATE_POWER]
        active = self._is_active(state)
        consumption = measured if measured is not None else (nominal if active else 0.0)
        data.indoor_temperature = self._indoor_temperature(state)

        if state is None:
            return consumption, None
        # Le capteur de puissance d'une clim (estimation du constructeur) suit
        # avec retard : il garde une valeur après l'arrêt et reste à 0 au
        # démarrage. Éteinte, elle ne consomme rien ; allumée (ou tout juste
        # allumée par le gestionnaire), sa puissance est déduite du compteur.
        boosted = self._state["climate_target"] is not None
        if state.state == HVACMode.OFF and not boosted:
            consumption = 0.0
        elif other is not None:
            consumption = deduced_power(
                grid=real_grid,
                production=data.production,
                other=other,
                # Sans soutirage mesurable : en boost on réserve la puissance
                # de boost ; sinon (allumée à la main) on garde le capteur.
                fallback=max(measured or 0.0, nominal)
                if boosted
                else (nominal if measured is None else measured),
                cap=max(measured or 0.0, CLIMATE_POWER_CAP * nominal),
            )
        off = state.state == HVACMode.OFF
        setpoint = state.attributes.get(ATTR_TEMPERATURE)
        target = self._state["climate_target"]
        started = self._state.get("climate_started", False)

        if target is not None:
            # Après un allumage par le gestionnaire, l'état peut tarder à suivre.
            previous = self._observed.get(LOAD_CLIMATE)
            settled = (
                not started
                or previous is None
                or _seconds_between(previous[1], now) > CLIMATE_SETTLE_S
            )
            if off and settled:
                # Éteinte à la main pendant le boost : on rend la main, et on
                # ne la rallume plus de nous-mêmes avant le prochain cycle.
                if started:
                    self._state["climate_no_start"] = self._state["cycle"]
                self._release_climate()
                target = None
            elif (
                not off
                and settled
                and setpoint is not None
                and abs(float(setpoint) - target) > 0.25
            ):
                # Consigne modifiée à la main pendant le boost : on la respecte
                # (et la clim reste allumée, l'utilisateur a repris la main).
                _LOGGER.debug("Consigne clim modifiée manuellement, boost abandonné")
                self._release_climate()
                target = None

        boosting = target is not None
        if not boosting:
            if off:
                if not (
                    self.conf[CONF_CLIMATE_AUTO_START]
                    and self._state.get("climate_no_start") != self._state["cycle"]
                ):
                    return consumption, None
            elif setpoint is None:
                return consumption, None
        if not off and not self._climate_mode_ok(state, data.season):
            return consumption, None

        low, high = self._comfort_band(data.season)
        return consumption, Load(
            key=LOAD_CLIMATE,
            nominal_power=nominal,
            current_power=consumption if boosting else 0.0,
            is_on=boosting,
            seconds_since_change=self._since_change(LOAD_CLIMATE, boosting, now),
            min_on_s=max(self.conf[CONF_MIN_ON], CLIMATE_MIN_ON) * 60,
            min_off_s=max(self.conf[CONF_MIN_OFF], CLIMATE_MIN_OFF) * 60,
            # Pièce déjà au bout de la bande de confort : le surplus va aux
            # charges suivantes (chauffe-eau, piscine).
            done=climate_boost_done(
                data.indoor_temperature,
                low,
                high,
                winter=data.season == SEASON_WINTER,
                boosting=boosting,
            ),
            start_fraction=CLIMATE_START_FRACTION,
            keep_fraction=CLIMATE_KEEP_FRACTION,
        )

    def _release_climate(self) -> None:
        """Oublie le boost sans toucher à la clim (l'utilisateur a repris la main)."""
        self._state.update(climate_base=None, climate_target=None, climate_started=False)

    async def _enforce_comfort(self, data: EnergyData, managed: bool) -> None:
        """Maintient la consigne dans la bande de confort hors boost, et
        marque « confort » quand la température est hors bande."""
        state = self._climate_state()
        if self._state["climate_target"] is not None and not managed:
            # Boost actif alors que la clim n'est plus pilotée : on restaure.
            await self._set_climate_boost(False, state)
            return
        if not managed or state is None or self._state["climate_target"] is not None:
            return
        if state.state == HVACMode.OFF:
            return  # éteinte : rien à borner, on ne touche pas à sa consigne

        low, high = self._comfort_band(data.season)
        setpoint = state.attributes.get(ATTR_TEMPERATURE)
        if setpoint is not None and (wanted := clamp(float(setpoint), low, high)) != float(
            setpoint
        ):
            await self._call(
                CLIMATE_DOMAIN,
                SERVICE_SET_TEMPERATURE,
                {ATTR_ENTITY_ID: state.entity_id, ATTR_TEMPERATURE: wanted},
            )

        temp = data.indoor_temperature
        decision = data.decisions.get(LOAD_CLIMATE)
        if temp is not None and decision and decision.reason != REASON_SURPLUS:
            cold = data.season == SEASON_WINTER and temp < low
            hot = data.season != SEASON_WINTER and temp > high
            if cold or hot:
                data.decisions[LOAD_CLIMATE] = Decision(decision.on, REASON_COMFORT)

    # --- Actions -----------------------------------------------------------

    async def _call(self, domain: str, service: str, data: dict[str, Any]) -> bool:
        try:
            await self.hass.services.async_call(domain, service, data, blocking=True)
        except HomeAssistantError as err:
            _LOGGER.warning("Échec de %s.%s sur %s : %s", domain, service, data, err)
            return False
        return True

    async def _apply(self, key: str, on: bool) -> bool:
        if key == LOAD_CLIMATE:
            return await self._set_climate_boost(on, self._climate_state())
        _LOGGER.debug("%s -> %s", key, "on" if on else "off")
        return await self._call(
            "homeassistant",
            SERVICE_TURN_ON if on else SERVICE_TURN_OFF,
            {ATTR_ENTITY_ID: self.conf[SWITCH_CONF[key]]},
        )

    async def _set_climate_boost(self, on: bool, state: State | None) -> bool:
        """Lance ou arrête le boost. Si la clim était éteinte, le gestionnaire
        l'allume (chauffage en hiver, froid en été) puis la rééteint à la fin."""
        if state is None:
            if not on:
                self._release_climate()
            return False

        season = season_for(dt_util.now().month, self.season_mode)
        winter = season == SEASON_WINTER
        low, high = self._comfort_band(season)
        entity = {ATTR_ENTITY_ID: state.entity_id}
        raw = state.attributes.get(ATTR_TEMPERATURE)
        is_off = state.state == HVACMode.OFF

        if on:
            # Chauffer jusqu'au haut de la bande en hiver, refroidir jusqu'au
            # bas en été : on stocke l'énergie solaire dans la maison.
            target = high if winter else low
            target = clamp(
                target,
                state.attributes.get(ATTR_MIN_TEMP, target),
                state.attributes.get(ATTR_MAX_TEMP, target),
            )
            base = target if raw is None else clamp(float(raw), low, high)
            if is_off:
                mode = HVACMode.HEAT if winter else HVACMode.COOL
                if mode not in (state.attributes.get(ATTR_HVAC_MODES) or [mode]):
                    return False
                if not await self._call(
                    CLIMATE_DOMAIN, SERVICE_SET_HVAC_MODE, {**entity, ATTR_HVAC_MODE: mode}
                ):
                    return False
                # Ventilation en automatique à chaque allumage (choix de l'utilisateur).
                fan = next(
                    (m for m in state.attributes.get(ATTR_FAN_MODES) or [] if str(m).lower() == "auto"),
                    None,
                )
                if fan is not None and state.attributes.get(ATTR_FAN_MODE) != fan:
                    await self._call(
                        CLIMATE_DOMAIN, SERVICE_SET_FAN_MODE, {**entity, ATTR_FAN_MODE: fan}
                    )
            # Consigne déjà au bout de la bande : rien à envoyer, mais le boost
            # est effectif (la clim consomme sur le solaire).
            ok = (raw is not None and float(raw) == target) or await self._call(
                CLIMATE_DOMAIN, SERVICE_SET_TEMPERATURE, {**entity, ATTR_TEMPERATURE: target}
            )
            if ok or is_off:
                self._state.update(
                    climate_base=base, climate_target=target, climate_started=is_off
                )
            return ok or is_off

        base = self._state["climate_base"]
        started = self._state.get("climate_started", False)
        if base is None:
            self._release_climate()
            return True
        await self._call(
            CLIMATE_DOMAIN,
            SERVICE_SET_TEMPERATURE,
            {**entity, ATTR_TEMPERATURE: clamp(base, low, high)},
        )
        if started and not is_off:
            await self._call(
                CLIMATE_DOMAIN, SERVICE_SET_HVAC_MODE, {**entity, ATTR_HVAC_MODE: HVACMode.OFF}
            )
        self._release_climate()
        return True

    # --- Bilan -------------------------------------------------------------

    def _roll_savings(self, today: date) -> None:
        """Remet à zéro les cumuls dont la période calendaire est révolue.

        La comparaison porte sur la date de début stockée : un changement de
        période survenu pendant un arrêt de Home Assistant est donc rattrapé
        au premier passage.
        """
        for period in PERIODS:
            start = period_start(today, period).isoformat()
            if self._state["savings_start"][period] != start:
                self._state["savings"][period] = 0.0
                self._state["savings_start"][period] = start

    def _account(
        self, now: datetime, elapsed: float, data: EnergyData, tariff: Tariff
    ) -> None:
        """Cumule import/export/autoconsommation et leur valeur en €."""
        self._roll_savings(now.date())
        if elapsed <= 0 or data.grid_power is None or data.consumption is None:
            return
        hours = elapsed / 3600
        day = self._state["day"]
        imported = max(0.0, data.grid_power) * hours / 1000
        exported = max(0.0, -data.grid_power) * hours / 1000
        day["import_kwh"] += imported
        day["export_kwh"] += exported
        day["cost"] += imported * data.price - exported * tariff.export
        if data.production is None:
            return  # production inconnue : autoconsommation et économie aussi
        produced = data.production * hours / 1000
        day["self_kwh"] += max(0.0, produced - exported)
        saved = max(0.0, produced - exported) * data.price
        day["savings"] += saved
        for period in PERIODS:
            self._state["savings"][period] += saved


def _seconds_between(start: datetime, end: datetime) -> float:
    """Durée réelle entre deux instants. Deux datetimes du même fuseau se
    soustraient en heure murale : au changement d'heure le résultat serait
    faux d'une heure, voire négatif."""
    return end.timestamp() - start.timestamp()


def _parse_time(value: str) -> time:
    return dt_util.parse_time(value) or time(0)
