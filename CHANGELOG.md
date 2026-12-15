# Changelog

Format : [Keep a Changelog](https://keepachangelog.com/fr/1.1.0/), versions [SemVer](https://semver.org/lang/fr/)
(0.x : l'intégration évolue encore). La version de référence est celle de
`custom_components/energy_manager/manifest.json` ; chaque version a un tag `vX.Y.Z` et une release GitHub,
que HACS affiche à la place d'un identifiant de commit. Procédure : voir [AGENTS.md](AGENTS.md).

## [0.2.4] - 2026-12-15

### Modifié
- La clim démarre en chauffage (ou en froid) dès que le solaire couvre 60 % de sa puissance de boost,
  au lieu de 70 % : avec 1 000 W, il suffit de 600 W de surplus après la marge. Elle continue
  tant que 50 % sont couverts.

## [0.2.3] - 2026-12-12

### Modifié
- Quand le gestionnaire allume la clim, il met aussi sa ventilation en automatique (mode « Auto » si la
  clim le propose). Le mode reste chauffage en hiver et froid en été.

## [0.2.2] - 2026-12-10

### Corrigé
- La clim ne démarre plus par-dessus une charge qui vient de démarrer : tant qu'une charge est dans sa
  durée minimale de marche (impossible à arrêter), sa puissance reste réservée et une charge plus
  prioritaire attend la fin du délai (chauffe-eau et clim ne tournent plus ensemble).
- Compteur « soutirage seul » retombé à 0 : la puissance des appareils sans capteur vus juste avant est
  retenue 15 min (médiane de 3 min), pour ne pas relancer une charge sur un surplus fictif.

## [0.2.1] - 2026-12-08

### Corrigé
- Puissance de la clim : le capteur (estimation du constructeur) suit avec retard. Clim éteinte = 0 W ;
  allumée, puissance déduite du compteur (plafonnée à 2 × la puissance de boost) ; sans soutirage
  mesurable, un boost réserve sa puissance de boost. Le chauffe-eau ne démarre plus sur le surplus que
  la clim vient de prendre.
- Une prise tout juste allumée réserve sa puissance pendant 90 s, le temps que sa mesure suive.
- La puissance réelle du chauffe-eau est apprise à chaque chauffe (2,4 à 2,6 kW mesurés pour 2 kW déclarés).

## [0.2.0] - 2026-11-03 à 2026-12-07

Versions intermédiaires non numérotées, regroupées ici.

### Ajouté
- Prix heures pleines / heures creuses, estimation de la consommation, saisons, bande de confort.
- Économies solaires par jour, semaine, mois et année.
- Réseau « soutirage seul » (Linky), talon de 400 W, prix HP/HC par défaut.
- Chauffe-eau : nuit sautée quand la prévision solaire du lendemain suffit.
- Appareils sans capteur (recharge voiture, plaques, four) déduits du Linky.
- Icône de l'intégration.
- Tableaux de bord d'exemple (`examples/`) : pilotage, analyse, Linky / Enedis, carte maison « coût par
  appareil ».

### Modifié
- Production solaire périmée (> 15 min) : plus aucun démarrage solaire ; puissance disponible bornée par
  la production.
- Hiver : le chauffage passe avant le chauffe-eau et la piscine.

## [0.1.0] - 2026-11-03

### Ajouté
- Première version : intégration Home Assistant de gestion d'énergie solaire (chauffe-eau, piscine,
  clim) installable par HACS.
