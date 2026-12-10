"""Tests du moteur de décision (sans Home Assistant)."""

from datetime import date, datetime, time
import importlib.util
from pathlib import Path
import sys
import types

# engine.py est chargé directement : le paquet importe Home Assistant.
_DIR = Path(__file__).parents[1] / "custom_components/energy_manager"


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(f"energy_manager.{name}", _DIR / filename)
    module = importlib.util.module_from_spec(spec)
    sys.modules[f"energy_manager.{name}"] = module
    spec.loader.exec_module(module)
    return module


sys.modules.setdefault("energy_manager", types.ModuleType("energy_manager"))
const = _load("const", "const.py")
engine = _load("engine", "engine.py")

Load = engine.Load
Tariff = engine.Tariff


def load(key, nominal=1000, *, on=False, current=None, since=3600, **kw):
    return Load(
        key=key,
        nominal_power=nominal,
        current_power=(nominal if current is None else current) if on else 0.0,
        is_on=on,
        seconds_since_change=since,
        min_on_s=600,
        min_off_s=300,
        **kw,
    )


def run(loads, grid, *, offpeak=False, left=12 * 3600, k=1.0, margin=100, max_import=300):
    available = engine.available_power(grid, loads)
    return engine.decide(
        loads,
        available,
        in_offpeak=offpeak,
        seconds_left_in_cycle=left,
        rentable_fraction=k,
        margin=margin,
        max_import=max_import,
    )


# --- Tarifs ---------------------------------------------------------------


def test_rentable_fraction_without_export():
    # 1 - HC/HP : exactement la règle « part solaire minimale rentable »
    assert Tariff(peak=0.2146, offpeak=0.1696).rentable_fraction == (
        (0.2146 - 0.1696) / 0.2146
    )


def test_rentable_fraction_with_export_is_higher():
    without = Tariff(0.25, 0.20).rentable_fraction
    with_export = Tariff(0.25, 0.20, export=0.10).rentable_fraction
    assert with_export > without
    assert Tariff(0.25, 0.25).rentable_fraction == 0.0


def test_rentable_fraction_never_when_export_pays_more_than_peak():
    # Vendre rapporte plus que consommer : on attend les heures creuses.
    assert Tariff(0.10, 0.05, export=0.20).rentable_fraction == 1.0
    assert Tariff(0.10, 0.05, export=0.10).rentable_fraction == 1.0


def test_price_by_period():
    tariff = Tariff(0.25, 0.20)
    assert tariff.price(False) == 0.25 and tariff.price(True) == 0.20


# --- Répartition ----------------------------------------------------------


def test_surplus_allocated_by_priority():
    loads = [load("wh", 2000), load("pool", 800), load("clim", 1000)]
    d = run(loads, grid=-3000)  # 3 kW injectés, 2,9 kW utilisables
    assert d["wh"].on and d["pool"].on and not d["clim"].on
    assert d["clim"].reason == engine.REASON_WAITING


def test_partial_coverage_starts_when_rentable():
    # k = 25 % : 500 W de surplus suffisent à lancer un chauffe-eau de 2 kW
    loads = [load("wh", 2000)]
    assert not run(loads, grid=-550, k=1.0)["wh"].on
    assert run(loads, grid=-650, k=0.25)["wh"].on


def test_load_specific_fraction_overrides_tariff():
    # Le boost clim exige une couverture complète même si le tarif est permissif
    loads = [load("clim", 1000, start_fraction=1.0, keep_fraction=0.6)]
    assert not run(loads, grid=-600, k=0.25)["clim"].on
    assert run(loads, grid=-1200, k=0.25)["clim"].on


def test_keep_fraction_hysteresis():
    loads = [load("clim", 1000, on=True, start_fraction=1.0, keep_fraction=0.6)]
    # 1 kW consommé, 300 W importés : 700 W couverts ≥ 600 W → on garde
    assert run(loads, grid=300, max_import=0)["clim"].on
    assert not run(loads, grid=500, max_import=0)["clim"].on


def test_running_load_kept_within_max_import():
    loads = [load("wh", 2000, on=True)]
    assert run(loads, grid=200)["wh"].on
    assert not run(loads, grid=800)["wh"].on


def test_anti_short_cycle_holds_state():
    loads = [load("wh", 2000, on=True, since=60)]
    d = run(loads, grid=1500)
    assert d["wh"].on and d["wh"].reason == engine.REASON_HOLD

    loads = [load("pool", 800, since=60)]
    d = run(loads, grid=-2000)
    assert not d["pool"].on and d["pool"].reason == engine.REASON_HOLD


def test_forced_in_offpeak_when_runtime_missing():
    loads = [load("wh", 2000, remaining_s=3600)]
    d = run(loads, grid=500, offpeak=True)
    assert d["wh"].on and d["wh"].reason == engine.REASON_FORCED


def test_forced_when_cycle_ends_soon_without_offpeak():
    loads = [load("pool", 800, remaining_s=2 * 3600)]
    assert not run(loads, grid=500, left=3 * 3600)["pool"].on
    assert run(loads, grid=500, left=2 * 3600)["pool"].on


def test_forced_load_consumes_budget_first():
    loads = [load("wh", 2000), load("pool", 800, remaining_s=3600)]
    d = run(loads, grid=-2500, offpeak=True)
    assert d["pool"].reason == engine.REASON_FORCED
    assert not d["wh"].on


def test_done_load_is_stopped():
    loads = [load("wh", 2000, on=True, current=0, done=True)]
    d = run(loads, grid=-3000)
    assert not d["wh"].on and d["wh"].reason == engine.REASON_DONE


def test_missing_measurement_keeps_surplus_loads_off():
    assert not run([load("pool", 800)], grid=None)["pool"].on


# --- Estimation de la consommation ----------------------------------------


def test_estimate_consumption():
    apps = [
        engine.Appliance("a", "Four", nominal=2000, is_on=True),
        engine.Appliance("b", "Lave-linge", nominal=1500, is_on=False),
        engine.Appliance("c", "Jacuzzi", nominal=0, is_on=None, measured=2126),
        engine.Appliance("d", "Inconnu", nominal=500, is_on=None),
    ]
    assert engine.estimate_consumption(250, apps) == 250 + 2000 + 2126


# --- Saisons ----------------------------------------------------------------


def test_season_auto_and_forced():
    assert engine.season_for(1, engine.SEASON_AUTO) == engine.SEASON_WINTER
    assert engine.season_for(7, engine.SEASON_AUTO) == engine.SEASON_SUMMER
    assert engine.season_for(1, engine.SEASON_SUMMER) == engine.SEASON_SUMMER


def test_priority_swaps_climate_and_pool():
    winter, summer = engine.PRIORITY[engine.SEASON_WINTER], engine.PRIORITY[engine.SEASON_SUMMER]
    assert winter.index(const.LOAD_CLIMATE) < winter.index(const.LOAD_POOL)
    assert summer.index(const.LOAD_POOL) < summer.index(const.LOAD_CLIMATE)
    assert set(winter) == set(summer) == set(const.LOADS)


# --- Utilitaires ------------------------------------------------------------


def test_in_window_across_midnight():
    assert engine.in_window(time(23), time(22), time(6))
    assert engine.in_window(time(3), time(22), time(6))
    assert not engine.in_window(time(12), time(22), time(6))
    assert engine.in_window(time(13), time(12), time(14))
    assert not engine.in_window(time(13), time(6), time(6))


def test_cycle_bounds():
    start, end = engine.cycle_bounds(datetime(2026, 7, 1, 3, 0), time(6))
    assert start == datetime(2026, 6, 30, 6, 0) and end == datetime(2026, 7, 1, 6, 0)
    start, _ = engine.cycle_bounds(datetime(2026, 7, 1, 7, 0), time(6))
    assert start == datetime(2026, 7, 1, 6, 0)


def test_period_start_week_is_iso_monday():
    # Mercredi 4 novembre 2026 → lundi 2 novembre
    assert engine.period_start(date(2026, 11, 4), "week") == date(2026, 11, 2)
    # Un lundi est son propre début de semaine ; un dimanche remonte 6 jours.
    assert engine.period_start(date(2026, 11, 2), "week") == date(2026, 11, 2)
    assert engine.period_start(date(2026, 11, 8), "week") == date(2026, 11, 2)
    # Semaine à cheval sur deux mois : 1er août 2026 (samedi) → lundi 27 juillet
    assert engine.period_start(date(2026, 8, 1), "week") == date(2026, 7, 27)
    # Semaine à cheval sur deux années : 1er janvier 2027 (vendredi) → 28 déc. 2026
    assert engine.period_start(date(2027, 1, 1), "week") == date(2026, 12, 28)


def test_period_start_month_and_year():
    assert engine.period_start(date(2026, 11, 30), "month") == date(2026, 11, 1)
    assert engine.period_start(date(2026, 12, 31), "year") == date(2026, 1, 1)
    assert engine.period_start(date(2027, 1, 1), "month") == date(2027, 1, 1)
    assert engine.period_start(date(2027, 1, 1), "year") == date(2027, 1, 1)
    # Année bissextile
    assert engine.period_start(date(2028, 2, 29), "month") == date(2028, 2, 1)


def test_period_start_accepts_datetime_and_rejects_unknown_period():
    assert engine.period_start(datetime(2026, 11, 4, 23, 59), "week") == date(2026, 11, 2)
    assert type(engine.period_start(datetime(2026, 11, 4), "month")) is date
    try:
        engine.period_start(date(2026, 11, 4), "decade")
    except ValueError:
        pass
    else:
        raise AssertionError("période inconnue acceptée")


def test_pool_required_hours():
    assert engine.pool_required_hours(None, 6, 2, 14) == 6
    assert engine.pool_required_hours(24, 6, 2, 14) == 12
    assert engine.pool_required_hours(32, 6, 2, 14) == 14
    assert engine.pool_required_hours(2, 6, 2, 14) == 2


def test_clamp():
    assert engine.clamp(17, 19, 23) == 19
    assert engine.clamp(25, 19, 23) == 23
    assert engine.clamp(21, 19, 23) == 21


# --- Compteur « soutirage seul » (Linky sans injection) ----------------------


def test_import_only_real_import_is_kept():
    assert engine.import_only_grid_power(450, 400, 0, 50) == (450, False)


def test_import_only_zero_import_estimates_injection():
    # Pas de soutirage, 2000 W de PV, 600 W de conso estimée : injection estimée.
    assert engine.import_only_grid_power(0, 600, 2000, 50) == (-1400, True)


def test_import_only_never_estimates_import():
    # Le compteur dit « pas de soutirage » : l'estimation ne peut pas être > 0.
    assert engine.import_only_grid_power(10, 600, 100, 50) == (0.0, True)


# --- Production périmée et puissance disponible bornée -----------------------


def test_is_stale():
    assert engine.is_stale(None, 900)  # jamais reçue / indisponible
    assert engine.is_stale(901, 900)
    assert not engine.is_stale(180, 900)  # ~3 min : cloud IzyPower normal


def test_available_power_capped_by_production():
    # Surplus estimé à 2610 W alors que le PV ne produit que 2132 W.
    assert engine.available_power(-2610, [], production=2132) == 2132


def test_available_power_not_capped_without_production():
    assert engine.available_power(-2610, []) == 2610
    assert engine.available_power(-2610, [], production=None) == 2610


def test_available_power_cap_never_negative_and_keeps_import():
    assert engine.available_power(300, [], production=0) == -300  # import réel conservé
    assert engine.available_power(-500, [], production=0) == 0.0


# --- Chauffe-eau : nuit sautée selon la prévision solaire du lendemain -------


def skip(forecast, *, threshold=4.0, factor=0.7, previous=False, needed=True):
    return engine.skip_night_heating(
        forecast, factor, threshold, skipped_previous_night=previous, needed=needed
    )


def test_skip_when_corrected_forecast_reaches_threshold():
    assert skip(6.0)  # 6 × 0,7 = 4,2 kWh ≥ 4


def test_no_skip_when_corrected_forecast_too_low():
    assert not skip(5.0)  # 5 × 0,7 = 3,5 kWh < 4


def test_no_skip_when_disabled_or_unknown():
    assert not skip(20.0, threshold=0)
    assert not skip(None)


def test_never_two_nights_in_a_row():
    assert not skip(20.0, previous=True)


def test_no_skip_when_nothing_to_heat():
    assert not skip(20.0, needed=False)


# --- Saisons : chauffage d'abord en hiver ----------------------------------


def test_winter_skip_threshold_adds_heating_reserve():
    # Hiver : 4 kWh + 3 h de boost à 1000 W = 7 kWh ; été : seuil inchangé.
    assert engine.night_skip_threshold(4.0, winter=True, climate_boost_w=1000) == 7.0
    assert engine.night_skip_threshold(4.0, winter=False, climate_boost_w=1000) == 4.0


def test_winter_skip_threshold_stays_disabled():
    assert engine.night_skip_threshold(0, winter=True, climate_boost_w=1000) == 0


def test_climate_boost_done_at_end_of_band():
    done = engine.climate_boost_done
    assert done(23.0, 19, 23, winter=True, boosting=True)
    assert not done(22.8, 19, 23, winter=True, boosting=True)
    assert done(24.0, 24, 27, winter=False, boosting=True)
    assert not done(None, 19, 23, winter=True, boosting=False)


def test_climate_boost_restart_needs_gap():
    done = engine.climate_boost_done
    # Arrêté à 23 °C : ne repart pas à 22,8 °C, seulement sous 22,5 °C.
    assert done(22.8, 19, 23, winter=True, boosting=False)
    assert not done(22.4, 19, 23, winter=True, boosting=False)
    assert done(24.3, 24, 27, winter=False, boosting=False)


def test_winter_heating_served_before_pool_and_takes_it_over():
    # 900 W de surplus, piscine (800 W) déjà en marche : la clim (70 % de
    # 1000 W) passe devant et la piscine s'arrête faute de budget.
    climate = load("climate", start_fraction=engine.CLIMATE_START_FRACTION)
    pool = load("pool", 800, on=True)
    result = run([climate, pool], grid=-100, k=0.25)
    assert result["climate"].on and not result["pool"].on


def test_climate_boost_waits_below_start_fraction():
    climate = load("climate", start_fraction=engine.CLIMATE_START_FRACTION)
    assert not run([climate], grid=-700, k=0.25)["climate"].on  # 600 < 700
    assert run([climate], grid=-800, k=0.25)["climate"].on


def test_unmeasured_power_from_real_import():
    # 8500 W soutirés, 0 W de solaire, 3700 W connus : 4800 W sans capteur.
    assert engine.unmeasured_power(3700, 8500, 0) == 4800
    # Soutirage + production inférieurs à l'estimation : rien à ajouter.
    assert engine.unmeasured_power(1500, 300, 800) == 0


# --- Puissance déduite du compteur (clim sans mesure fiable) ---------------


def test_deduced_power_from_real_import():
    # 497 W soutirés, 1234 W produits, 400 W de talon : la clim prend le reste.
    assert engine.deduced_power(grid=497, production=1234, other=400, fallback=1000, cap=2000) == 1331


def test_deduced_power_capped_when_oven_runs():
    # Four de 2,4 kW en plus : au-delà du plafond, ce n'est plus la clim.
    assert engine.deduced_power(grid=3000, production=1200, other=400, fallback=1000, cap=2000) == 2000


def test_deduced_power_without_import_bounded_by_production():
    # Compteur à 0 : la maison ne consomme pas plus que la production.
    assert engine.deduced_power(grid=None, production=1300, other=400, fallback=1000, cap=2000) == 900
    assert engine.deduced_power(grid=None, production=3000, other=400, fallback=1000, cap=2000) == 1000
    assert engine.deduced_power(grid=None, production=200, other=400, fallback=1000, cap=2000) == 0


def test_deduced_power_unknown_production_uses_fallback():
    assert engine.deduced_power(grid=None, production=None, other=400, fallback=1000, cap=2000) == 1000


def test_started_climate_reserves_surplus_from_water_heater():
    """Clim tout juste lancée (capteur encore à 0) : sa puissance déduite est
    réservée, le chauffe-eau ne démarre pas sur le même surplus."""
    climate_power = engine.deduced_power(
        grid=None, production=1429, other=400, fallback=1000, cap=2000
    )
    loads = [
        Load("climate", 1000, climate_power, True, 60, start_fraction=0.7, keep_fraction=0.5),
        Load("water_heater", 2500, 0, False, 9999),
    ]
    available = engine.available_power(-(1429 - 400 - climate_power), loads, 1429)
    result = engine.decide(
        loads,
        available,
        in_offpeak=False,
        seconds_left_in_cycle=36000,
        rentable_fraction=0.25,
        margin=100,
        max_import=300,
    )
    assert result["climate"].on
    assert not result["water_heater"].on


# --- Charge verrouillée par sa durée minimale de marche --------------------


def test_priority_load_does_not_start_on_surplus_of_locked_load():
    """10/12 12 h 20 : chauffe-eau lancé depuis 90 s (10 min minimum), 1185 W
    disponibles. La clim, prioritaire, ne doit pas démarrer par-dessus."""
    loads = [
        Load("climate", 1000, 0, False, 9999, start_fraction=0.7, keep_fraction=0.5),
        Load("water_heater", 2400, 2361, True, 90, min_on_s=600),
    ]
    result = engine.decide(
        loads, 1185, in_offpeak=False, seconds_left_in_cycle=36000,
        rentable_fraction=0.25, margin=100, max_import=300,
    )
    assert not result["climate"].on
    assert result["water_heater"].on


def test_priority_load_takes_over_once_lock_ends():
    loads = [
        Load("climate", 1000, 0, False, 9999, start_fraction=0.7, keep_fraction=0.5),
        Load("water_heater", 2400, 2361, True, 700, min_on_s=600),
    ]
    result = engine.decide(
        loads, 1185, in_offpeak=False, seconds_left_in_cycle=36000,
        rentable_fraction=0.25, margin=100, max_import=300,
    )
    assert result["climate"].on
    assert not result["water_heater"].on


def test_locked_load_alone_keeps_surplus_reason():
    loads = [Load("water_heater", 2400, 2361, True, 90, min_on_s=600)]
    result = engine.decide(
        loads, 1185, in_offpeak=False, seconds_left_in_cycle=36000,
        rentable_fraction=0.25, margin=100, max_import=300,
    )
    assert result["water_heater"] == engine.Decision(True, engine.REASON_SURPLUS)


def test_remembered_unmeasured():
    samples = [(0, 3000), (100, 700), (130, 720), (160, 690), (190, 710)]
    # médiane des 3 dernières minutes : le pic de 3 kW, plus ancien, est ignoré
    assert engine.remembered_unmeasured(samples, 200) == 705
    assert engine.remembered_unmeasured(samples, 190 + 901) == 0
    assert engine.remembered_unmeasured([], 0) == 0
