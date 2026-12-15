# Historique des interventions

Journal des travaux faits avec Claude, pour reprendre sans relire les anciennes conversations.
L'état à jour de l'installation est dans [CLAUDE.md](CLAUDE.md) ; ce fichier dit comment on y
est arrivé et ce qui reste à faire. Aucun secret ici : ils sont dans `secrets.yaml` d'ESPHome.

## 15 décembre 2026 : clim démarrée à 60 % de solaire (0.2.4)

Question : soleil, panneaux qui produisent, mais ni clim ni chauffe-eau à midi. Normal : production
≈ 1,1 kW, maison ≈ 405 W, budget ≈ 610 W après la marge de 100 W, sous les seuils (clim 70 % de
1 000 W = 700 W, chauffe-eau 25 % de 2 500 W = 625 W, seuil de rentabilité HP/HC). Il faisait
18,9 °C : l'utilisateur a choisi d'abaisser le démarrage de la clim à 60 % (`CLIMATE_START_FRACTION`),
maintien inchangé à 50 %. Copié dans `/config/custom_components` (sauvegarde
`/config/energy_manager.bak-1215`), HA redémarré.

## 12 décembre 2026 : store de la baie vitrée positionné au temps de course

Store mesuré par l'utilisateur : 34 s pour se fermer, 37 s pour s'ouvrir. Module Zigbee Tuya TS130F
(`cover.controlebaievitree_volets_volets`, IEEE `a4:c1:38:fa:81:e9:f6:21`, quirk `TuyaTS130ESTC`).

- Son `set_cover_position` ne marche pas : 50 % demandé = store en bas, même après `calibration_time`
  (0xF003, cluster 0x0102, dixièmes de s ; 600 → 370) et un cycle de calibration (0xF001 : 0 = début,
  1 = fin). En revanche ouvrir / fermer font tourner le moteur toute la durée (37 s) quoi qu'il croie.
- Remplacé par le volet modèle `cover.store_baie_vitree` (« Store baie vitrée ») : position =
  `input_number.store_baie_position`, ordres → `script.store_baie_aller_a` (ouvre ou ferme, attend,
  stop ; copie dans [examples/store_baie.yaml](examples/store_baie.yaml)) et `script.store_baie_stop`.
- Pièges vus : un ordre Zigbee peut mettre 5 s à être acquitté (ZHA le renvoie) alors que le moteur a
  déjà démarré → chrono lancé à l'envoi, attente en parallèle. Le rouleau grossit en s'enroulant :
  h = 0,6·u + 0,4·u² (u = fraction du temps de course), ajusté sur deux mesures (40 % à mi-temps
  en ouverture, 75 % fermé à 66 % du temps de fermeture). Vérifié : 40 → 75 % correct.
- `automation.store_baie_suivre_les_commandes_directes` recopie la position annoncée par le module
  quand il bouge sans le script (interrupteur, « Pied ouvre store BT ») : fiable à 0 et 100 seulement.

## 12 décembre 2026 : ventilation de la clim en « Auto » (0.2.3)

Demande : quand le gestionnaire allume la clim, mettre la ventilation en automatique (le mode reste
chauffage en hiver). `fan_modes` de la Daikin : `Auto`, `Silence`, `1` à `5`. Le gestionnaire envoie
`climate.set_fan_mode: Auto` juste après `set_hvac_mode`, seulement quand c'est lui qui l'allume.
Copié dans `/config/custom_components` (sauvegarde `/config/energy_manager.bak-1212`), HA redémarré.

## 10 décembre 2026 : arrosage mesuré, jamais piloté

Demande : ne pas piloter l'arrosage depuis le module énergie, mais garder sa consommation. Les
deux pompes (« Prise dehors devant (pompe) », « Pompe (interrupteur) ») restent des appareils
mesurés d'`energy_manager` (lecture seule : le gestionnaire ne commande que la clim du bas, la
piscine et le chauffe-eau). Retirées puis remises le même jour après précision de l'utilisateur.

## 8 décembre 2026 : chauffe-eau et clim sur le même surplus

Demande : trop d'énergie consommée, chauffe-eau et clim qui démarrent ensemble sans soleil pour deux.
Analyse du 28 novembre au 8 décembre (historique HA, minute par minute) :

- Production 4 à 7 kWh/jour, pointe ≈ 1,3 kW ; surplus au mieux ≈ 900 W. En heures pleines, 65 à
  90 % de l'énergie du chauffe-eau (2,4 à 2,6 kW réels, déclaré 2 kW) venait du réseau.
- `sensor.puissance_clim_bas` (estimation Daikin) est en retard : 0 W au démarrage du boost, donc
  le chauffe-eau démarrait une minute après sur le même surplus (5, 7 et 8 décembre) ; valeur figée
  (jusqu'à 1,9 kW) après l'arrêt, comptée comme consommation : surplus sous-estimé, rien ne
  démarrait (7 décembre 14 h 13 : 850 W perdus) ; boost coupé à tort au bout de 20 min.
- Corrigé dans `energy_manager` (0.2.1) : clim éteinte = 0 W ; allumée, puissance déduite du Linky
  (`deduced_power`, plafond 2 × boost) ; prise tout juste allumée : puissance réservée 90 s ;
  puissance réelle du chauffe-eau apprise (`nominal` dans le stockage). Vérifié par les tests du
  moteur et un essai du coordinateur avec un faux Home Assistant.
- Le gros de la facture n'est pas pilotable par l'algorithme : recharge des voitures (35 à 40 kWh
  les nuits de charge), talon de 400 W (≈ 1,10 €/jour en heures pleines), appareil de 2,3 kW de
  7 h 15 à 8 h 15, clim allumée à la main le matin avant le soleil.

## 10 décembre 2026 : Zigbee absent après redémarrage du PC

- ZHA (« Zigbee (Sonoff ZBDongle-E) », clé SONOFF Dongle Plus V2 sur `/dev/ttyACM0`) en `setup_retry` :
  « serial port locked by another application ». Coupable : l'add-on **Silicon Labs Multiprotocol**
  (déprécié, démarrage automatique), qui prenait le port au démarrage sans pouvoir parler à la clé
  (« secondary seems unresponsive » : la clé a le firmware Zigbee EZSP, pas le multiprotocole).
- Add-on arrêté et passé en démarrage **manuel** ; ZHA rechargé, appareils revenus. Ne pas le
  relancer : avec `autoflash_firmware`, il pourrait reflasher la clé et casser le réseau Zigbee.
  L'intégration OTBR « Silicon Labs Multiprotocol » reste en échec (inutile, à supprimer un jour).
- Garde-fous : add-on en démarrage manuel et sans chien de garde ; `automation.alerte_reseau_zigbee_hors_ligne`
  notifie si les prises imprimante, dehors devant et machine à laver sont indisponibles ensemble 10 min
  (aussi vérifié 10 min après chaque démarrage de HA).

## 10 décembre 2026 : clim et chauffe-eau encore ensemble

Signalé par l'utilisateur : à 12 h 20 la clim a démarré alors que le chauffe-eau tournait. La
correction du 8 ne couvrait que l'ordre inverse (clim puis chauffe-eau). Deux causes, corrigées (0.2.2) :

- Le chauffe-eau, lancé à 12 h 18, était dans ses 10 min de marche minimale : la clim, prioritaire,
  a pris le surplus qu'il consommait sans pouvoir l'arrêter. `decide()` retire maintenant d'emblée
  la puissance des charges verrouillées ; la clim prend le relais à la fin du délai.
- À 12 h 03 et 12 h 18 le chauffe-eau a démarré sur un surplus fictif : ≈ 700 W d'un appareil sans
  capteur, invisibles quand le Linky est à 0. Après l'arrêt le gestionnaire les oubliait et
  recommençait. Il retient maintenant le non-mesuré vu juste avant pendant 15 min
  (`remembered_unmeasured`, médiane de 3 min). Le premier essai raté reste inévitable.

## 9 décembre 2026 : prise du lave-vaisselle retirée définitivement

- À 1 h 05 le lave-vaisselle chauffe (1 900 W, 7,5 A) ; à 1 h 16 la prise ne répond plus et le Linky
  perd 2 000 W ; aucun disjoncteur n'a sauté, aucune commande de HA. L'utilisateur avait déjà eu
  des problèmes avec cette prise : il la retire définitivement.
- Retirée du tableau Énergie, de `energy_manager`, des tableaux de bord (onglet « Lave-vaisselle »
  supprimé) ; aide `binary_sensor.lave_vaisselle_en_marche` supprimée. Appareil ZHA gardé et
  renommé, avec `automation.rappel_prise_defectueuse_rebranchee` (notification si elle revient).
- « Switch pompe » aussi muet depuis 1 h 06 : l'utilisateur va le réappairer sur place.
- L'impression programmée de 1 h n'a pas démarré : prise allumée à 1 h 00, imprimante restée
  indisponible dans HA jusqu'à 14 h 14. Cause non cherchée.

## 8 décembre 2026 : tableau de bord « Coûts énergie »

- Nouveau tableau `energie-couts` ([examples/couts.yaml](examples/couts.yaml)) : coûts et kWh, HP / HC,
  par période et par appareil. Nouvelle carte `cout-periodes-card` et option `grid` de
  `cout-appareils-card` (reste de la maison, total facturé, part de chaque appareil).
- Onglet `elec` du tableau Aperçu : les 12 appareils du tableau Énergie dans « Analyse », la
  répartition et le graphique de statistiques (l'entité morte `sensor.prisejacuzzi_puissance_2` est
  retirée), plus les deux tableaux de coût.
- Économie solaire ajoutée : colonne « Économie solaire » de `cout-periodes-card` (options `solar` et
  `export`) et barres vertes des graphiques par jour. Calcul : production − injection estimée, heure
  par heure, au prix de l'heure. Les barres empilées d'apexcharts demandent une valeur par jour ou
  par heure pour chaque série, même nulle (`data_generator`), et l'axe via `apex_config.yaxis`
  (l'axe de la carte coupe les barres empilées).

## 7 décembre 2026 : coût des appareils en heures pleines et creuses

Demande : le coût en euros de chaque appareil dans « Analyse énergie », séparé HP / HC et total.

- Carte maison `cout-appareils-card` (JavaScript, sans dépendance) en tête de l'onglet
  « Appareils » : calcul à partir des statistiques horaires existantes, donc historique disponible
  tout de suite, sans nouveau capteur. Vérifiée sur un faux HA (classement des heures, remises à
  zéro ignorées, bornes des périodes à l'heure de Paris) puis dans HA : novembre-décembre cohérent
  (mois en cours : 29,77 € dont 17,35 € en HC, surtout recharge voiture, chauffe-eau et piscine).
- Le coût dépend des prix actuels des aides `input_number` : un changement de tarif s'applique
  aussi aux périodes passées.

## 2 décembre 2026 : la prise du grille-pain passe au lave-vaisselle

L'utilisateur a branché le lave-vaisselle sur la prise du grille-pain (ZHA TS011F).

- Appareil renommé « Prise Lave-vaisselle », 11 entités `grille_pain_*` renommées en
  `lave_vaisselle_*` (le courant s'appelait « Terasse » par erreur : « Courant »). Les
  statistiques suivent le renommage : l'ancienne consommation du grille-pain reste dans l'historique.
- Aide Modèle « Lave-vaisselle en marche » (`binary_sensor.lave_vaisselle_en_marche`) : seuil
  ramené de 50 à 10 W (lavage à faible puissance).
- `energy_manager` : appareil « Grille-pain » remplacé par « Lave-vaisselle » (2 000 W, capteur
  `sensor.lave_vaisselle_puissance`) ; les autres options repassées à l'identique.
- Tableau Énergie, tableaux « Aperçu » (onglet Lave-vaisselle) et « Analyse énergie »,
  `examples/analyse.yaml` et page Améliorations mis à jour.

## 23 novembre 2026 : chauffage d'abord en hiver

Analyse de 30 jours de mesures : production de 1 à 9 kWh/jour (pointe 1,5 à 1,9 kW), surplus
perdu jusqu'à 4 kWh les jours de soleil, clim éteinte 80 % du temps donc jamais boostée, seuil
de boost (1100 W disponibles) atteint 0 à 90 min/jour, piscine filtrée 6 h/jour.

- Clim : option « allumer la clim éteinte sur surplus » (activée dans HA) ; boost dès 70 % de
  couverture solaire (50 % pour continuer) ; arrêt quand la pièce atteint le bout de la bande
  de confort ; cycles d'au moins 20 min de marche et 10 min d'arrêt.
- Piscine : durée de filtration d'hiver (3 h) distincte de celle d'été (6 h).
- Chauffe-eau : en hiver, la nuit n'est sautée que si la prévision couvre aussi 3 h de chauffage.

## 5 novembre 2026

### Module Linky : passage du Wi-Fi à l'ESP-NOW

**Problème de départ.** Le module Linky (ESP32-C3 au compteur, MAC `AA:BB:CC:DD:EE:02`) perdait
souvent le Wi-Fi : −89 dBm vers la box. Il publiait à la fois par l'API ESPHome et par MQTT,
d'où deux appareils « Linky » et des entités `_2` dans HA.

**Cause aggravante découverte en cours de route.** Le C3 s'accrochait à l'étendeur du jardin
(« Freebox-out », firmware ESP32 NAT Router Extended 7.2.0), qu'il captait mieux, avec une
adresse fixe 192.168.1.<IP fixe> qui n'existe pas derrière le NAT de l'étendeur (192.168.4.x).
L'étendeur l'affichait en 0.0.0.0 et le module était hors ligne depuis le 4 novembre 7 h 41.
Un répéteur NAT ne convient de toute façon pas à ESPHome : HA ne peut pas joindre l'API.

**Solution retenue : ESP-NOW + passerelle.**
- Le C3 du compteur (`linky-tic.yaml`) n'a plus de connexion Wi-Fi : il lit la TIC (mode standard,
  9600 bauds, GPIO20) et envoie ses mesures en ESP-NOW chiffré (`packet_transport`, clé
  `linky_espnow_cle`) toutes les 10 s, sur le canal 6.
- L'ancien étendeur du jardin devient la passerelle (`linky-passerelle.yaml`, ESP32 classique
  ESP32-D0WD-V3, MAC `AA:BB:CC:DD:EE:03`, IP 192.168.1.<IP du répéteur>). Il reçoit l'ESP-NOW et publie dans
  HA par le Wi-Fi.

**Déroulé.**
1. Le menu OTA de l'étendeur ne prend que les mises à jour de son propre firmware (adresse
   personnalisée réglable seulement par le port série) : premier flash obligatoirement en USB.
2. Compilation dans ESPHome Builder, téléchargement du firmware « factory », flash avec
   `esptool` 5.4.0 depuis le PC. Il a fallu installer le pilote CP2102 de l'étendeur.
3. Flash du C3 en USB (puce USB intégrée, pas de pilote).
4. Premier essai sans réception (`Send failed`) : au jardin, la passerelle s'était connectée à
   « Freebox-38A244 » (canal 2) au lieu de « Lapin » (canal 6). Correctif : la passerelle ne
   connaît plus que « Lapin » (`wifi_ssid2`), qu'elle capte à −27 dB. Liaison établie.
5. Nettoyage de HA :
   - suppression des anciens appareils Linky ESPHome et MQTT ;
   - entités de la passerelle renommées sans suffixe, en reprenant l'historique de l'ancien
     module (renommer l'ancienne entité vers l'identifiant visé avant de la supprimer, puis
     donner cet identifiant à la nouvelle) ;
   - `linky.yaml` (ancienne configuration du C3) archivé dans ESPHome Builder.
6. Changement de fournisseur (Gaz de Bordeaux, contrat HP/HC) : index Tempo retirés.
7. Allègement demandé : une seule mesure remonte, **« Consommation instantanée »**
   (`sensor.linky_consommation_instantanee`, SINSTS en VA, historique depuis le 26 octobre).
   Retirés : doublons (NRJ, 00 à 03), phases 1 à 3, total, index HC/HP, puissance active
   (CCASN), tarif, registre de statuts.

**Mis à jour dans HA pour la nouvelle entité.**
- Tableaux « Aperçu » (défaut), « Maison » (graphique « Consommation instantanée (24 h) »)
  et « Gestion énergie » (jauge « Consommation instantanée » dans « Maintenant », à la place
  de la jauge conditionnelle « Réseau (Linky) » qui faisait doublon ; tuiles Wi-Fi de l'ancien
  MQTT retirées).
- `automation.conso_maison_musique`.
- Aide Modèle « Puissance soutirée réseau » (`sensor.puissance_soutiree_reseau`) : elle lisait
  encore les anciennes entités, d'où « Linky hors ligne » ; la source du surplus est repassée à
  « Linky (mesure réelle) ».
- `energy_manager` n'utilise pas le Linky (puissance réseau non configurée).

**Suivi de disponibilité de la consommation instantanée** (aides HA, section « Mesure Linky »
de « Gestion énergie ») :
- `binary_sensor.linky_consommation_disponible` (aide Modèle) : allumé quand la liaison est
  active (`binary_sensor.linky_status`) et que la consommation est un nombre.
- `sensor.linky_disponibilite_24_h` et `sensor.linky_disponibilite_7_jours` (aides
  Statistiques d'historique, en %) : comptées à partir du 5 novembre 14 h 56, création du
  capteur, pour ne pas compter comme coupure le temps d'avant. Les fenêtres se remplissent
  d'ici le 6 novembre (24 h) et le 12 novembre (7 jours).
- `sensor.linky_coupures_24_h` : nombre de coupures sur 24 h.
- Graphique « Consommation disponible (24 h) ».

**Diagnostics ajoutés sur la passerelle :** « Réseau Wi-Fi » et « Réseaux visibles »
(liste des réseaux captés avec leur signal), en plus de « Status » et du signal Wi-Fi.

### Relais Madoka (clim du haut)

- Le relais avait perdu le Bluetooth : `on_disconnect` ne retente qu'une fois. Ajout d'un
  `interval` qui relance la connexion chaque minute, d'un capteur « Bluetooth connecté » et d'un
  bouton « Redémarrer » ; installé par le réseau, reconnecté.
- Débrancher puis rebrancher l'ESP32 ne demande pas de réappairage : les clés sont en flash.
- Un ESP32-C3 conviendrait (BLE), mais il faudrait réappairer ; on garde l'ESP32 actuel.
- Le relais Madoka ne doit pas servir de passerelle ESP-NOW : le Bluetooth partage la radio.

### Caméra du placard

- Anneau LED retiré de tout le projet : ESPHome, paquet HA, script Fusion (quatre plots pour
  porter la carte), schéma de câblage, schéma et PCB KiCad (J3 et R2 retirés, broche 11 de J1
  non reliée), documentation. La photo compte sur la lumière ambiante.

### Boîtier ESP32 à clipser

- Script Fusion 360 [projets-3d-esp32/linky/a_BoiteESP32DevKit/](https://github.com/Aratist/projets-3d-esp32/tree/main/linky/a_BoiteESP32DevKit) :
  bac et couvercle clipsé sans vis pour un ESP32 DevKit, encoche USB, passe-fil, aérations.
  Copié aussi dans le dossier des scripts de Fusion
  (`%APPDATA%\Autodesk\Autodesk Fusion 360\API\Scripts\a_boitier_esp32`).
- Corrigé après un premier essai : les esquisses sur plans décalés partaient de z = 0 (fond
  absent, blocs flottants). La copie dans Fusion ne suit pas le dépôt automatiquement.

### Répéteurs Wi-Fi ESP32 (recherche)

Firmwares NAT (martin-ger `esp32_nat_router`, dchristl extended, Tasmota Range Extender) : les
appareils derrière sont injoignables par HA. Seule la branche `esp32_wifi_repeater` de martin-ger
garde le même réseau (pont de niveau 2), encore expérimentale et à compiler. Pour le Linky,
l'ESP-NOW reste la meilleure solution.

## Reste à faire

- [ ] **Flasher le nouveau firmware du C3 du compteur** en USB :
  `Téléchargements\linky-tic-ap-firmware.factory.bin` (932 Ko, SHA-256
  `737402d9cceada12beb01ffcb19ef63241df0cecebe017300852ab3dda86f136`), puce `esp32c3`,
  adresse 0x0. Il n'envoie plus que la consommation et le temps de marche, et ouvre le point
  d'accès « Linky TIC » (canal 6, mot de passe `linky_tic_ap_mdp`) avec un serveur web sur
  http://192.168.4.1. Point d'accès pas encore testé sur la carte.
- [ ] Fixer le canal Wi-Fi de « Lapin » sur 6 dans la box : sinon la liaison ESP-NOW se coupe.
- [ ] Ajouter une clé de chiffrement à l'API ESPHome de la passerelle (facultatif).
