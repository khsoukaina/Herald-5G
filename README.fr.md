# HERALD sur free5GC : banc réel + analyse + SUMO

HERALD mesure le **préavis** que les alertes réseau donnent avant qu'une liaison de téléconduite ne devienne
insuffisante, puis en déduit une vitesse sûre par segment pour des navettes. Ce kit fait tourner la mesure sur un
**vrai cœur free5GC** (tous les NF, NEF compris) avec un gNB et un UE **UERANSIM** et le plan utilisateur **gtp5g**,
puis l'analyse et la boucle fermée **SUMO**. Vous lancez tout sur votre machine ; rien n'a été exécuté ailleurs.

```
 TRACES (une fois)          BANC free5GC (une machine Linux, Docker)                        ANALYSE + SUMO
 21 traces                  01 cœur free5GC v4.3.1 + gNB      05 abonnements au vrai NEF      30 préavis par source
 22 prédicteur  ──modèle──► 02 abonné (WebUI)                 06 moniteur QoS à l'UPF ──┐     31 tables de vitesse
                            03 UE + tunnel GTP-U vérifié      07 NWDAF Python ──────────┤     40 ligne SUMO
                            04 AF HERALD                      vrai NEF ◄────────────────┘     42 simulations
                            09 netem sur le GTP-U (N3)        ──► AF : arrivée horodatée      50 figures
                            10 épisodes · 11 rejeu des traces · 12 alerte native ? · 13 SBI · 14 bilan
```

## Ce qui est réel, ce qui est émulé (à reprendre tel quel dans le papier)

| Élément | Statut | Détail |
| --- | --- | --- |
| Cœur 5G SA (NRF, AMF, SMF, UPF, PCF, UDM, UDR, AUSF, NSSF, CHF, NEF) | réel | free5GC v4.3.1 (NEF v1.2.7, API Monitoring Event) |
| gNB, UE, tunnel GTP-U | réel (radio simulée) | UERANSIM ; plan utilisateur noyau gtp5g |
| Dégradations | injectées | tc/netem sur le GTP-U (UDP 2152) des deux sens ; N2, PFCP, SBI intacts |
| Abonnement AF → NEF → UDM → AMF | réel, mesuré | `results/tables/subscription_setup.csv` |
| Alerte native LOSS_OF_CONNECTIVITY (AMF → NEF → AF) | réelle, testée | l'AMF de free5GC accepte l'abonnement mais n'émet jamais l'événement : `native_check.csv` |
| QoS non garantie, surveillance QoS, chemin direct UPF → NEF | absents de free5GC | remplacés par le moniteur QoS à l'UPF |
| Moniteur QoS | émulé | sondes ICMP 50/s depuis l'espace réseau de l'UPF vers l'UE, à travers le vrai tunnel |
| Livraison des alertes du moniteur et du NWDAF | **vrai NEF** | postées sur l'interface de rappel du NEF ; traitement NEF et envoi à l'AF = code réel du NEF |
| NWDAF | Python (absent de free5GC) | enregistré dans le vrai NRF, API Nnwdaf_EventsSubscription, modèle de 22 |
| OAuth2 entre AF et NEF | désactivé (option) | `free5gc.oauth: false` |
| Horloges | une seule | tout tourne sur la même machine |

## Tout d'un seul coup

```bash
./run_all.sh --quick      # essai court de toute la chaîne
./run_all.sh              # campagne complète
```
Traces → comparaison de 4 modèles de boosting (LightGBM, XGBoost, CatBoost, HistGradientBoosting) et choix du meilleur (22) → free5GC → banc (épisodes, rejeu avec le NWDAF,
alerte native) → préavis, vitesses, SUMO → benchmark avec / sans HERALD (60) → figures.

## 0. Installation (une fois)

Prérequis : Ubuntu 22.04 ou 24.04, Docker Engine + `docker compose`, votre utilisateur dans le groupe `docker`, sudo.

```bash
unzip herald-free5gc.zip && cd herald-free5gc
./00_setup.sh                          # Python (venv), SUMO via pip
source .venv/bin/activate && source .env
bench/00_host_setup.sh                 # tshark, tcpdump, jq, gawk... + module noyau gtp5g v0.9.5
```

## 1. Test sans banc (vérifie l'installation)

```bash
./run_smoke_test.sh                    # trace synthétique, délais de secours, jusqu'aux figures
```

## 2. Traces réelles -> prédicteur (avant le banc)

Mettez vos traces dans `data/raw/`, renseignez `traces.files` et `traces.columns` dans `config/herald.yaml`, puis :

```bash
./run_traces.sh                        # 21 + 22 ; écrit data/predictor/model.pkl pour le NWDAF
```

## 3. Banc free5GC

```bash
bench/01_core_up.sh                    # free5GC + gNB (pull des images v4.3.1, sinon construction)
bench/02_provision_ue.sh               # abonné imsi-208930000000001, GPSI msisdn-0900000000
bench/run_bench.sh --quick             # essai court de toute la chaîne (≈ 15 min)
bench/run_bench.sh                     # campagne complète (longue : 200 répétitions × 4 profils × 2 charges)
```

`run_bench.sh` enchaîne 03 → 04 + 07 (arrière-plan) → 05 → 06 (arrière-plan) → 08 → 10 → 11 → 12 → 13 → 14.
Pour lancer les étapes à la main, voir le guide (document) livré avec ce kit. Arrêt d'urgence : `bench/stop_bench.sh`.
Arrêt du cœur : `bench/01_core_up.sh down`.

## 4. Analyse, SUMO, figures

```bash
./run_analysis.sh                      # 30 -> 31 -> 40 -> 42 -> 60 (benchmark) -> 50
```

Résultats : `results/tables/` (préavis mesurés, contrôle natif, abonnements, vitesses), `results/closed_loop/`,
`results/figures/`. Toute ligne de préavis dont la provenance contient « fallback » n'utilise aucune mesure : ne pas publier.
