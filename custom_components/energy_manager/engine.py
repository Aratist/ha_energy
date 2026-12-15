"""Moteur de décision pur (aucun import Home Assistant, testable unitairement).

Convention de signe : puissance réseau > 0 = soutirage (import),
puissance réseau < 0 = injection (export de surplus solaire).

Principe d'optimisation du coût : un appareil différable (chauffe-eau,
piscine) ne démarre en heures pleines que si le surplus solaire couvre au
moins la « part rentable » de sa puissance, c'est-à-dire la part à partir de
laquelle le démarrer maintenant ne coûte pas plus cher que de l'attendre en
heures creuses. Sinon il est rattrapé pendant les heures creuses.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from statistics import median

from .const import LOAD_CLIMATE, LOAD_POOL, LOAD_WATER_HEATER

REASON_SURPLUS = "surplus"  # en marche grâce au solaire (rentable)
REASON_FORCED = "forced"  # en marche forcée (heures creuses / fin de cycle)
REASON_COMFORT = "comfort"  # chauffage/clim nécessaire au confort (hors bande)
REASON_DONE = "done"  # objectif atteint pour le cycle
REASON_WAITING = "waiting"  # à l'arrêt, en attente de surplus
REASON_HOLD = "hold"  # état maintenu (anti court-cycle)
REASON_MANUAL = "manual"  # pilotage automatique désactivé
REASON_INACTIVE = "inactive"  # équipement indisponible / non éligible

REASONS = [
    REASON_SURPLUS,
    REASON_FORCED,
    REASON_COMFORT,
    REASON_DONE,
    REASON_WAITING,
    REASON_HOLD,
    REASON_MANUAL,
    REASON_INACTIVE,
]

SEASON_AUTO = "auto"
SEASON_WINTER = "winter"
SEASON_SUMMER = "summer"
SEASONS = [SEASON_AUTO, SEASON_WINTER, SEASON_SUMMER]
WINTER_MONTHS = {11, 12, 1, 2, 3}

# Ordre de priorité des charges selon la saison : en hiver le chauffage passe
# avant la piscine, en été c'est l'inverse.
PRIORITY = {
    SEASON_WINTER: [LOAD_CLIMATE, LOAD_WATER_HEATER, LOAD_POOL],
    SEASON_SUMMER: [LOAD_WATER_HEATER, LOAD_POOL, LOAD_CLIMATE],
}

# Périodes calendaires des cumuls d'économie solaire (semaine ISO, mois, année).
PERIOD_WEEK = "week"
PERIOD_MONTH = "month"
PERIOD_YEAR = "year"
PERIODS = (PERIOD_WEEK, PERIOD_MONTH, PERIOD_YEAR)

# Le « boost » de la clim stocke de la chaleur (ou du frais) dans la maison pour
# le soir, en heures pleines. Une partie se perd avant de servir : on estime que
# 30 à 40 % de l'énergie du boost peut venir du réseau sans surcoût. Le
# démarrage exige donc 60 % de solaire (70 % avant la 0.2.4, choix de
# l'utilisateur : en décembre le surplus dépasse à peine 700 W) ; une fois
# lancé, 50 % suffisent.
CLIMATE_START_FRACTION = 0.6
CLIMATE_KEEP_FRACTION = 0.5
# Le boost s'arrête quand la pièce atteint le bout de la bande de confort, et ne
# reprend qu'après un écart de cette valeur (°C).
CLIMATE_RESTART_GAP = 0.5
# Compresseur : cycles plus longs que pour une simple prise (minutes).
CLIMATE_MIN_ON = 20
CLIMATE_MIN_OFF = 10


@dataclass(frozen=True)
class Tariff:
    """Prix de l'énergie en €/kWh."""

    peak: float  # heures pleines
    offpeak: float  # heures creuses
    export: float = 0.0  # revente du surplus (0 = surplus perdu)

    def price(self, in_offpeak: bool) -> float:
        return self.offpeak if in_offpeak else self.peak

    @property
    def rentable_fraction(self) -> float:
        """Part de la puissance d'un appareil que le surplus doit couvrir pour
        qu'un démarrage en heures pleines coûte au plus autant qu'en heures
        creuses : (1-f)·HP + f·export ≤ HC  ⇔  f ≥ (HP-HC)/(HP-export).

        Si la revente vaut au moins le prix HP, vendre rapporte plus que de
        consommer : rien ne démarre sur surplus en heures pleines."""
        if self.peak <= self.export:
            return 1.0
        return max(0.0, min(1.0, (self.peak - self.offpeak) / (self.peak - self.export)))


@dataclass
class Appliance:
    """Appareil mesuré ou estimé, pour reconstituer la consommation."""

    key: str
    name: str
    nominal: float  # W consommés quand il est allumé
    is_on: bool | None = None  # None = état inconnu
    measured: float | None = None  # W mesurés si un capteur existe

    @property
    def power(self) -> float:
        if self.measured is not None:
            return self.measured
        return self.nominal if self.is_on else 0.0


def estimate_consumption(baseline: float, appliances: list[Appliance]) -> float:
    """Consommation estimée : talon de la maison + appareils connus."""
    return baseline + sum(a.power for a in appliances)


@dataclass
class Load:
    """Charge pilotable telle que vue par le moteur."""

    key: str
    nominal_power: float  # W consommés quand la charge démarre
    current_power: float  # W consommés actuellement (0 si arrêtée)
    is_on: bool
    seconds_since_change: float
    min_on_s: float = 0.0
    min_off_s: float = 0.0
    remaining_s: float = 0.0  # durée garantie restant due sur le cycle
    done: bool = False
    start_fraction: float | None = None  # part solaire requise (None = tarif)
    keep_fraction: float | None = None  # part solaire pour rester en marche


@dataclass
class Decision:
    """Décision du moteur pour une charge."""

    on: bool
    reason: str


def season_for(month: int, mode: str) -> str:
    """Saison effective : forcée, ou déduite du mois (nov. à mars = hiver)."""
    if mode in (SEASON_WINTER, SEASON_SUMMER):
        return mode
    return SEASON_WINTER if month in WINTER_MONTHS else SEASON_SUMMER


def in_window(now: time, start: time, end: time) -> bool:
    """Indique si `now` est dans la plage [start, end[, minuit compris."""
    if start == end:
        return False
    if start < end:
        return start <= now < end
    return now >= start or now < end


def cycle_bounds(now: datetime, reset: time) -> tuple[datetime, datetime]:
    """Bornes du cycle journalier courant, qui commence chaque jour à `reset`."""
    start = now.replace(
        hour=reset.hour, minute=reset.minute, second=reset.second, microsecond=0
    )
    if start > now:
        start -= timedelta(days=1)
    return start, start + timedelta(days=1)


def period_start(day: date, period: str) -> date:
    """Premier jour de la période calendaire contenant `day` : lundi de la
    semaine (ISO), 1er du mois ou 1er janvier."""
    if isinstance(day, datetime):
        day = day.date()
    if period == PERIOD_WEEK:
        return day - timedelta(days=day.weekday())
    if period == PERIOD_MONTH:
        return day.replace(day=1)
    if period == PERIOD_YEAR:
        return day.replace(month=1, day=1)
    raise ValueError(f"Période inconnue : {period}")


def import_only_grid_power(
    measured: float,
    consumption: float,
    production: float,
    threshold: float,
) -> tuple[float, bool]:
    """Puissance réseau d'un compteur qui ne mesure que le soutirage.

    Retourne (puissance, estimée). Au-dessus de `threshold` le soutirage est
    réel ; sinon on ignore la mesure (0 ≈ pas de soutirage, injection
    inconnue) et on estime l'injection : min(0, consommation − production).
    """
    if measured > threshold:
        return measured, False
    return min(0.0, consumption - production), True


def unmeasured_power(estimate: float, grid_import: float, production: float) -> float:
    """Puissance des appareils non mesurés (voiture, plaques, four…).

    Quand le compteur mesure un vrai soutirage, la maison consomme au moins
    soutirage + production : ce que l'estimation n'explique pas vient
    d'appareils sans capteur.
    """
    return max(0.0, grid_import + max(0.0, production) - estimate)


def deduced_power(
    *,
    grid: float | None,
    production: float | None,
    other: float,
    fallback: float,
    cap: float,
) -> float:
    """Puissance d'une charge en marche dont le capteur n'est pas fiable (clim
    dont la mesure arrive en retard), déduite du compteur.

    `grid` est la puissance réseau réellement mesurée (None si le compteur ne
    dit rien : pas de capteur, ou compteur « soutirage seul » sous son seuil),
    `other` la consommation connue du reste de la maison. Avec une mesure, la
    charge consomme ce que le reste n'explique pas, plafonné à `cap` (au-delà,
    c'est un appareil sans capteur). Sans mesure, on suppose `fallback`, mais
    sans soutirage la maison ne consomme pas plus que la production.
    """
    if grid is not None:
        value = grid + max(0.0, production or 0.0) - other
    elif production is not None:
        value = min(fallback, production - other)
    else:
        value = fallback
    return max(0.0, min(cap, value))


def remembered_unmeasured(
    samples: list[tuple[float, float]],
    now: float,
    *,
    window_s: float = 180.0,
    max_age_s: float = 900.0,
) -> float:
    """Puissance des appareils sans capteur à retenir quand le compteur ne
    mesure plus rien (compteur « soutirage seul » retombé à 0).

    `samples` = (instant, puissance non mesurée) relevés tant que le soutirage
    était réel. Un appareil sans capteur vu juste avant tourne sans doute
    encore : on garde la médiane des `window_s` dernières secondes de relevés
    (insensible à un pic isolé) pendant `max_age_s`, puis on l'oublie.
    """
    if not samples or now - samples[-1][0] > max_age_s:
        return 0.0
    last = samples[-1][0]
    return median(v for t, v in samples if last - t <= window_s)


def is_stale(age_s: float | None, limit_s: float) -> bool:
    """Une mesure est périmée si on ne l'a jamais reçue ou si elle est trop vieille."""
    return age_s is None or age_s > limit_s


def available_power(
    grid_power: float | None,
    loads: list[Load],
    production: float | None = None,
) -> float | None:
    """Puissance disponible si aucune charge pilotée ne tournait.

    Si la production solaire est connue (et à jour), la puissance disponible
    ne peut pas la dépasser : cela borne les excès dus à une estimation.
    """
    if grid_power is None:
        return None
    value = -grid_power + sum(load.current_power for load in loads if load.is_on)
    if production is not None:
        value = min(value, max(0.0, production))
    return value


def decide(
    loads: list[Load],
    available: float | None,
    *,
    in_offpeak: bool,
    seconds_left_in_cycle: float,
    rentable_fraction: float,
    margin: float,
    max_import: float,
) -> dict[str, Decision]:
    """Répartit la puissance disponible entre les charges.

    `loads` est trié par priorité décroissante. Les charges en marche forcée
    sont servies en premier, puis le surplus est attribué dans l'ordre.
    Une charge démarre si le surplus couvre sa part rentable ; une charge déjà
    en marche est conservée tant que le déficit reste inférieur à
    `max_import` (hystérésis).
    """
    budget = None if available is None else available - margin
    decisions: dict[str, Decision] = {}

    def must_run(load: Load) -> bool:
        return (
            not load.done
            and load.remaining_s > 0
            and (in_offpeak or load.remaining_s >= seconds_left_in_cycle)
        )

    ordered = [l for l in loads if must_run(l)] + [l for l in loads if not must_run(l)]

    # Une charge en marche qu'on ne peut pas encore arrêter (durée minimale de
    # marche) consomme quoi qu'on décide : sa puissance est retirée d'emblée,
    # pour qu'une charge plus prioritaire ne démarre pas sur le même surplus.
    locked = {
        l.key
        for l in ordered
        if l.is_on and not must_run(l) and l.seconds_since_change < l.min_on_s
    }
    if budget is not None:
        budget -= sum(l.current_power for l in ordered if l.key in locked)

    for load in ordered:
        if load.done:
            want, reason = False, REASON_DONE
        elif must_run(load):
            want, reason = True, REASON_FORCED
        elif budget is None:
            want, reason = False, REASON_WAITING
        else:
            start = rentable_fraction if load.start_fraction is None else load.start_fraction
            keep = start if load.keep_fraction is None else load.keep_fraction
            if load.key in locked:
                # Sa puissance est déjà retirée du budget : on la lui rend
                # pour juger si elle garde assez de soleil.
                want = budget + load.current_power >= keep * load.current_power - max_import
            elif load.is_on:
                want = budget >= keep * load.current_power - max_import
            else:
                want = budget >= start * load.nominal_power
            reason = REASON_SURPLUS if want else REASON_WAITING

        if want != load.is_on:
            min_s = load.min_on_s if load.is_on else load.min_off_s
            if load.seconds_since_change < min_s:
                want, reason = load.is_on, REASON_HOLD

        if want and budget is not None and load.key not in locked:
            budget -= load.current_power if load.is_on else load.nominal_power

        decisions[load.key] = Decision(want, reason)

    return decisions


def skip_night_heating(
    forecast_kwh: float | None,
    factor: float,
    threshold_kwh: float,
    *,
    skipped_previous_night: bool,
    needed: bool = True,
) -> bool:
    """Faut-il sauter la chauffe de nuit du chauffe-eau pour attendre le soleil ?

    Oui seulement si la fonction est activée (seuil > 0), qu'il reste de la
    chauffe à faire, que la prévision corrigée (prévision × facteur) atteint le
    seuil, et que la nuit précédente n'a pas déjà été sautée : sans sonde dans
    le ballon, on ne prend jamais le risque de deux nuits sans chauffe.
    """
    if threshold_kwh <= 0 or forecast_kwh is None or skipped_previous_night or not needed:
        return False
    return forecast_kwh * factor >= threshold_kwh


def night_skip_threshold(
    threshold_kwh: float, *, winter: bool, climate_boost_w: float, reserve_hours: float = 3.0
) -> float:
    """Seuil de prévision pour sauter la chauffe de nuit du chauffe-eau.

    En hiver le surplus sert d'abord au chauffage : la prévision doit couvrir
    en plus `reserve_hours` de boost de la clim, sinon le chauffe-eau, servi
    après elle, ne trouverait pas de soleil le lendemain.
    """
    if threshold_kwh <= 0 or not winter:
        return threshold_kwh
    return threshold_kwh + climate_boost_w * reserve_hours / 1000


def climate_boost_done(
    temp: float | None, low: float, high: float, *, winter: bool, boosting: bool
) -> bool:
    """Le boost est-il inutile ? Oui quand la pièce a atteint le bout de la
    bande de confort (haut en hiver, bas en été). Hystérésis : un boost arrêté
    ne reprend qu'après un écart de CLIMATE_RESTART_GAP."""
    if temp is None:
        return False
    gap = 0.0 if boosting else CLIMATE_RESTART_GAP
    return temp >= high - gap if winter else temp <= low + gap


def pool_required_hours(
    water_temp: float | None, fixed_hours: float, min_hours: float, max_hours: float
) -> float:
    """Durée de filtration : règle « température / 2 », sinon durée fixe."""
    if water_temp is None:
        return fixed_hours
    return max(min_hours, min(max_hours, water_temp / 2))


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))
