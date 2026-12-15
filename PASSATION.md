# Passation : reprendre la conversation avec Claude

Fichier à donner en début de nouvelle conversation (« lis PASSATION.md, CLAUDE.md et HISTORIQUE.md
puis continue »). État au **15 décembre 2026**. Les règles durables sont dans [CLAUDE.md](CLAUDE.md),
le journal détaillé dans [HISTORIQUE.md](HISTORIQUE.md), les versions dans [CHANGELOG.md](CHANGELOG.md).

## 1. Contexte

- Utilisateur francophone, ingénieur électronique / informatique, DevOps-SRE. Réponses en français,
  concises, en tableaux ; une question seulement si elle change l'action.
- Home Assistant 2026.12 sous HAOS (URL réelle connue de l'utilisateur ; anonymisée ici en
  `https://homeassistant.example.com`). Accès de Claude par un jeton longue durée dans la variable
  d'environnement `HA_TOKEN` de la session cloud (jamais écrit dans un fichier).
- Dépôts : `Aratist/ha_energy` (public, intégration `energy_manager` + tableaux de bord, ce dépôt)
  et `Aratist/projets-3d-esp32` (privé : boîtiers Fusion 360, ESPHome Linky / Madoka / Tesla, caméras).

## 2. Comment Claude agit sur Home Assistant

| Besoin | Moyen |
|---|---|
| États, historique, journal, services | API REST (`/api/states`, `/api/history/period`, `/api/logbook`, `/api/services/...`) |
| Tableaux de bord, statistiques, ZHA, registres | WebSocket (`lovelace/config(/save)`, `recorder/statistics_during_period`, `zha/devices`, `config/entity_registry/*`) |
| Automatisations, scripts | `/api/config/automation/config/<id>`, `/api/config/script/config/<id>` |
| Options d'`energy_manager` | flux d'options `/api/config/config_entries/options/flow` (entrée `01M6GTD1E844PY6VYCXS94WK0B`) |
| Copier des fichiers dans `/config` | terminal de l'add-on SSH (`core_ssh`) via ingress : démarrer l'add-on, envoyer en base64 par morceaux, vérifier le md5, arrêter l'add-on |
| Mettre à jour l'intégration | copie directe de `custom_components/energy_manager` dans `/config/custom_components/`, sauvegarde `/config/energy_manager.bak-MMJJ`, vérifier la config, redémarrer HA |

Les scripts d'aide de la session (`ws.py`, `sup.py`, `tty.py`, `push_em.py`…) étaient dans le
scratchpad temporaire : ils sont perdus avec la session, à réécrire si besoin (quelques lignes chacun).

Interdits : saisir le mot de passe HA de l'utilisateur, lire `secrets.yaml`, effacer la flash des
relais Madoka et Tesla, choisir une IP sans accord, relancer l'add-on **Silicon Labs Multiprotocol**
(voir § 4), pousser des tags ou créer des releases depuis la session (refusé : c'est l'action GitHub
« Release » qui le fait).

## 3. Gestionnaire d'énergie (`energy_manager`), version 0.2.4

- Pilote **seulement** la clim du bas (`climate.daikinap85642`), le chauffe-eau
  (`switch.chauffe_eau_prise_1`, ≈ 2,5 kW) et la piscine (`switch.piscine_prise_1`). Tout le reste est
  seulement mesuré (jacuzzi, machine à laver, imprimante 3D et sa lampe, **les deux pompes
  d'arrosage : mesurées, jamais pilotées**).
- Réglages actuels : talon 400 W, marge 100 W, import toléré 300 W, chauffe-eau 2 500 W / 3 h mini,
  clim boost 1 000 W avec allumage automatique sur surplus, confort hiver 19–23 °C, prix HP 0,1752 € /
  HC 0,1320 € (HC 22 h–6 h), revente 0 €.
- Seuils de démarrage sur surplus (budget = surplus − marge) :
  - clim : **60 %** de 1 000 W = 600 W (abaissé de 70 % le 15/12 à la demande de l'utilisateur),
    maintien tant que 50 % ;
  - chauffe-eau : 25 % de 2 500 W ≈ 625 W (= point d'équilibre HP/HC).
- Évolutions de cette conversation (détails dans CHANGELOG.md) :

| Version | Date | Changement |
|---|---|---|
| 0.2.1 | 08/12 | Puissance de la clim déduite du compteur (son capteur est en retard) ; puissance réelle du chauffe-eau apprise ; réserve de 90 s après allumage |
| 0.2.2 | 10/12 | Une charge dans sa durée minimale de marche garde sa puissance réservée (la clim ne démarre plus par-dessus le chauffe-eau) ; consommation non mesurée mémorisée quand le Linky affiche 0 |
| 0.2.3 | 12/12 | Ventilation de la clim mise en « Auto » quand le gestionnaire l'allume (le mode reste chauffage en hiver) |
| 0.2.4 | 15/12 | Démarrage de la clim à 60 % de solaire au lieu de 70 % |

- Versionnement : SemVer, `manifest.json` + section `CHANGELOG.md` à chaque changement de
  `custom_components/` (test `tests/test_release.py`). Au push, l'action GitHub « Release » crée le tag
  et la release ; HACS affiche le numéro (v0.2.3 vue dans HA le 15/12).
- Tests : `python3 -m pytest -q tests` (54 tests).
- Vérifié le 15/12 vers 12 h 25 : après le redémarrage, le gestionnaire a arrêté le chauffe-eau
  (démarré à 12 h 15 sur ≈ 625 W de surplus, puis 1,4 kW tirés du réseau) et démarré la clim en
  chauffage sur le surplus.

## 4. Autres interventions de cette conversation

| Date | Sujet | Résultat |
|---|---|---|
| 08/12 | Analyse 28/11–08/12 | HP ≈ 15 kWh/j, HC ≈ 27 kWh/j (dont voiture ≈ 13 kWh/j) ; chauffe-eau souvent sur le réseau en HP ; appareil inconnu de 2,3 kW vers 7 h 15–8 h 15 |
| 08/12 | Tableau « Coûts énergie » (`energie-couts`) | Coût HP / HC / total par jour et par période, économie solaire, coûts par appareil (`cout-appareils-card.js`, cartes `cout-appareils-card` et `cout-periodes-card`) ; onglet `elec` du tableau Aperçu complété |
| 09/12 | Prise Zigbee du lave-vaisselle | A coupé le lave-vaisselle en pleine chauffe : retirée définitivement (tableau Énergie, gestionnaire, tableaux). **Si l'utilisateur parle de la rebrancher, lui rappeler ses nombreux problèmes** ; automatisation `rappel_prise_defectueuse_rebranchee` |
| 10/12 | Zigbee après redémarrage | ZHA bloqué : l'add-on **Silicon Labs Multiprotocol** (déprécié) tenait le port de la clé Sonoff. Add-on arrêté, démarrage manuel, ne pas le relancer. Alerte `automation.alerte_reseau_zigbee_hors_ligne` |
| 10/12 | Prise piscine | Tuya (cloud), hors ligne depuis le 05/12 14 h 52 (disjoncteur coupé ou Wi-Fi). Pilotage auto piscine **désactivé** (`switch.gestionnaire_d_energie_piscine_automatique`), à réactiver quand elle revient |
| 10/12 | Arrosage | Pompes gardées dans le gestionnaire pour la mesure, jamais pilotées |
| 11/12 | Obsidian | Inutile dans le conteneur ; proposé d'ouvrir le dépôt comme coffre Obsidian sur le PC |
| 12/12 | Store de la baie vitrée | Le module Tuya TS130F ne sait pas aller à une position (même calibré). Nouveau volet `cover.store_baie_vitree` : script `store_baie_aller_a` (37 s ouverture / 34 s fermeture, courbe d'enroulement 0,6, chrono lancé à l'envoi de l'ordre), `store_baie_stop`, suivi `input_number.store_baie_position`, automatisation de recopie `store_baie_suivi`. Vérifié : 75 % demandé = 75 % obtenu. Tableaux Aperçu et `maison-pilotage` passés sur le nouveau volet (avec curseur) |

## 5. À faire / points ouverts

- [ ] Prise piscine : la remettre sous tension, puis réactiver le pilotage automatique de la piscine.
- [ ] Switch pompe (`light.switch_pompe`, Zigbee) : à réappairer par l'utilisateur.
- [ ] Observer la clim avec le seuil à 60 % (temps de marche, température atteinte, coût).
- [ ] Pistes d'économie évoquées : préchauffage clim 5 h–6 h (HC), jacuzzi à décaler avant 6 h,
      identifier l'appareil de 2,3 kW du matin.
- [ ] Facultatif : supprimer les entrées inutiles « Silicon Labs Multiprotocol » (OTBR) et la 2e entrée
      ZHA non chargée ; chercher pourquoi l'impression 3D programmée du 09/12 n'a pas démarré.
- [ ] Facultatif : automatisation qui met la ventilation de la clim en « Auto » même quand elle est
      allumée à la main.
- [ ] `projets-3d-esp32` : changements non commités (rotation 180° de `camera-bal.yaml`,
      `impression-3d/addon-pont-creality/`), à commiter seulement sur demande.
- [ ] Linky : voir « Reste à faire » d'HISTORIQUE.md (firmware du C3, canal 6 de « Lapin »).
