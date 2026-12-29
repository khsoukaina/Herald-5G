# Chiffres clés (berlin)

## Sécurité à temps de tour égal (62)
source : `results/berlin/tables/iso_efficiency.csv` ; exposure_pct = dégradations abordées trop vite ; param = ρ (HERALD) ou latence de référence (B2)

```
 budget_pct              policy  in_budget  param  exposure_pct  unsafe_per_100km  lap_overhead_pct
         10             B0_full       True    NaN          71.3               197                 0
         10          B1_prudent      False    NaN             0                 0               109
         10          B2_latency       True    0.1          45.3               125              8.74
         10           B5_nef_ia       True    NaN            62               172             -1.29
         10        B6_herald_ia       True      4          19.1              53.6               7.7
         10  B6r_herald_sans_ia       True      4          22.3              62.8              7.95
         10 B6u_herald_uniforme       True     10            62               172             -1.29
         25             B0_full       True    NaN          71.3               197                 0
         25          B1_prudent      False    NaN             0                 0               109
         25          B2_latency       True    0.1          45.3               125              8.74
         25           B5_nef_ia       True    NaN            62               172             -1.29
         25        B6_herald_ia       True    2.5          10.7              31.3              21.2
         25  B6r_herald_sans_ia       True    2.5          12.1              35.7              20.8
         25 B6u_herald_uniforme       True     10            62               172             -1.29
         50             B0_full       True    NaN          71.3               197                 0
         50          B1_prudent      False    NaN             0                 0               109
         50          B2_latency       True    0.1          45.3               125              8.74
         50           B5_nef_ia       True    NaN            62               172             -1.29
         50        B6_herald_ia       True    0.5          1.73              4.94              47.2
         50  B6r_herald_sans_ia       True    0.5          1.94              5.59                47
         50 B6u_herald_uniforme       True     10            62               172             -1.29
```

ρ de fonctionnement (62) : **4**

## Ablation appariée par graine (83), aux ρ des trois budgets
source : `results/berlin/tables/ablation_paired.csv` ; d_exp_pts < 0 : la première politique expose moins

```
 rho            what  exp_a_pct  exp_b_pct  d_exp_pts  d_exp_lo  d_exp_hi  p_paired_t  seeds_lower  n_seeds  d_lap_pct_of_B0
 0.5    AI on HERALD       1.73       1.94     -0.207    -0.759     0.346       0.358            3        5            0.234
 0.5 risk map, no AI       1.94       71.3      -69.4     -87.6     -51.2    0.000454            5        5               47
 0.5 speed law on AI       1.73         62      -60.3     -72.2     -48.4     0.00015            5        5             48.5
 2.5    AI on HERALD       10.7       12.1      -1.43     -3.75     0.878        0.16            4        5            0.433
 2.5 risk map, no AI       12.1       71.3      -59.2     -81.4     -37.1     0.00175            5        5             20.8
 2.5 speed law on AI       10.7         62      -51.4     -65.5     -37.2    0.000544            5        5             22.5
   4    AI on HERALD       19.1       22.3      -3.23     -4.91     -1.54     0.00603            5        5           -0.242
   4 risk map, no AI       22.3       71.3        -49     -65.1       -33     0.00106            5        5             7.95
   4 speed law on AI       19.1         62      -42.9     -50.5     -35.4    9.54e-05            5        5                9
```

## Carte de risque hors échantillon (27)
source : `results/cross/tab_riskmap.csv` ; capture = part des dégradations de test dans les 20 % de ligne les plus risqués (hasard 0,2)

```
      dataset    rat  passes_train  passes_test  events_train  events_test  onset_resolution_s   auc  auc_lo  auc_hi  capture  capture_lo  capture_hi  capture_in_sample
   Berlin V2X    LTE            28           12           183           55                1.06 0.631   0.454   0.774    0.462       0.248       0.621              0.497
DoNext H-Bahn 5G NSA           114           49            32           28                5.93   0.7   0.583   0.778    0.453       0.179       0.635              0.518
```

## Qualité de l'IA nécessaire pour que les promesses de préavis servent (28)
source : `results/berlin/tables/notice_sensitivity.csv` ; gain de temps de parcours PRÉVU par la table, à budget de risque égal, contre HERALD sans IA

```
 rho  budget_pct  recall_now  saving_now_pct  recall_for_1pct_saving  saving_at_50pct  saving_at_80pct
   4          10       0.127               0                     0.2             29.5             34.8
 2.5          25       0.127               0                     0.2             24.3             46.3
 0.5          50       0.127               0                     0.2             8.57             22.3
```

## Incertitudes (68) : uncertainty
source : `results/berlin/tables/uncertainty.csv`

```
       bloc                                 mesure  valeur  ic_bas  ic_haut  n
modele_test                      annoncees_>=3.83s   0.127  0.0556    0.183  6
modele_test                       avance_mediane_s       7       7        9  6
       sumo                       B0_full:exposure    73.9    65.7     82.1 10
       sumo                     B0_full:mean_lap_s     722     697      746 10
       sumo                     B5_nef_ia:exposure    63.6    56.9     70.2 10
       sumo                   B5_nef_ia:mean_lap_s     713     689      737 10
       sumo                  B6_herald_ia:exposure    18.2    13.3     23.1 10
       sumo                B6_herald_ia:mean_lap_s     774     752      797 10
       sumo              S0_aucune_alerte:exposure    73.9    65.7     82.1 10
       sumo            S0_aucune_alerte:mean_lap_s     722     697      746 10
       sumo        diff_B5_nef_ia-B0_full:exposure   -10.3   -14.2    -6.45 10
       sumo      diff_B5_nef_ia-B0_full:mean_lap_s   -8.67   -11.4    -5.98 10
       sumo     diff_B6_herald_ia-B0_full:exposure   -55.7   -64.7    -46.7 10
       sumo   diff_B6_herald_ia-B0_full:mean_lap_s    52.5    32.6     72.5 10
       sumo   diff_B6_herald_ia-B5_nef_ia:exposure   -45.4     -53    -37.7 10
       sumo diff_B6_herald_ia-B5_nef_ia:mean_lap_s    61.2      41     81.4 10
```

## Scénarios SUMO (63) : bench3_rwon_bm1
source : `results/berlin/tables/bench3_rwon_bm1.csv`

```
          policy                         scenario  graines  trop_vite_pct  trop_vite_sd  passages_avertis_pct  passages_repetes_pct  trop_vite_100km  arret_urgence_s  tour_s  tour_sd  ralent_inutiles_km
S0_aucune_alerte                        1. No NEF        5           71.3          15.1                     0                  67.1              197         5.27e+03     727     35.7                   0
         B0_full 2. Standard NEF (reactive alert)        5           71.3          15.1                     0                  67.1              197         5.27e+03     727     35.7                   0
       B5_nef_ia              3. NEF + AI (NWDAF)        5           31.9          6.91                  61.9                    69             88.8         2.37e+03     680     28.2               0.247
```

## Scénarios SUMO (63) : bench3_rwon_bm1_herald
source : `results/berlin/tables/bench3_rwon_bm1_herald.csv`

```
          policy                         scenario  graines  trop_vite_pct  trop_vite_sd  passages_avertis_pct  passages_repetes_pct  trop_vite_100km  arret_urgence_s   tour_s  tour_sd  ralent_inutiles_km
S0_aucune_alerte                        1. No NEF        5           71.3          15.1                     0                  67.1              197         5.27e+03      727     35.7                   0
         B0_full 2. Standard NEF (reactive alert)        5           71.3          15.1                     0                  67.1              197         5.27e+03      727     35.7                   0
       B5_nef_ia              3. NEF + AI (NWDAF)        5           31.9          6.91                  61.9                    69             88.8         2.37e+03      680     28.2               0.247
    B6_herald_ia   4. NEF + AI + HERALD speed law        5              0             0                  64.3                  54.2                0                0 1.23e+03     1.37               0.168
```

## Scénarios SUMO (63) : bench3_rwon_bm1_herald_rho4
source : `results/berlin/tables/bench3_rwon_bm1_herald_rho4.csv`

```
          policy                         scenario  graines  trop_vite_pct  trop_vite_sd  passages_avertis_pct  passages_repetes_pct  trop_vite_100km  arret_urgence_s  tour_s  tour_sd  ralent_inutiles_km
S0_aucune_alerte                        1. No NEF       10           73.9          11.5                     0                    68              202          5.4e+03     722     33.8                   0
         B0_full 2. Standard NEF (reactive alert)       10           73.9          11.5                     0                    68              202          5.4e+03     722     33.8                   0
       B5_nef_ia              3. NEF + AI (NWDAF)       10           63.6          9.28                  21.9                  68.5              174         4.65e+03     713       33              0.0823
    B6_herald_ia   4. NEF + AI + HERALD speed law       10           18.2          6.86                  22.3                  66.5             51.3         1.37e+03     774     31.5              0.0831
```

## Scénarios SUMO (63) : bench3_rwon_bm1_herald_rho5
source : `results/berlin/tables/bench3_rwon_bm1_herald_rho5.csv`

```
          policy                         scenario  graines  trop_vite_pct  trop_vite_sd  passages_avertis_pct  passages_repetes_pct  trop_vite_100km  arret_urgence_s  tour_s  tour_sd  ralent_inutiles_km
S0_aucune_alerte                        1. No NEF       10           73.9          11.5                     0                    68              202          5.4e+03     722     33.8                   0
         B0_full 2. Standard NEF (reactive alert)       10           73.9          11.5                     0                    68              202          5.4e+03     722     33.8                   0
       B5_nef_ia              3. NEF + AI (NWDAF)       10           63.6          9.28                  21.9                  68.5              174         4.65e+03     713       33              0.0823
    B6_herald_ia   4. NEF + AI + HERALD speed law       10           32.2          7.44                  21.3                  67.3             89.6         2.39e+03     749     33.1               0.088
```

## Scénarios SUMO (63) : bench3_rwon_bm1_nbench_herald
source : `results/berlin/tables/bench3_rwon_bm1_nbench_herald.csv`

```
          policy                         scenario  graines  trop_vite_pct  trop_vite_sd  passages_avertis_pct  passages_repetes_pct  trop_vite_100km  arret_urgence_s   tour_s  tour_sd  ralent_inutiles_km
S0_aucune_alerte                        1. No NEF        5           71.3          15.1                     0                  67.1              197         5.27e+03      727     35.7                   0
         B0_full 2. Standard NEF (reactive alert)        5           71.3          15.1                     0                  67.1              197         5.27e+03      727     35.7                   0
       B5_nef_ia              3. NEF + AI (NWDAF)        5           65.1          9.78                  13.7                  67.5              181         4.84e+03      724     35.4              0.0691
    B6_herald_ia   4. NEF + AI + HERALD speed law        5              0             0                  12.9                  54.2                0                0 1.23e+03    0.768              0.0181
```

## Scénarios SUMO (63) : bench3_rwon_bm1_nbench_herald_rho4
source : `results/berlin/tables/bench3_rwon_bm1_nbench_herald_rho4.csv`

```
          policy                         scenario  graines  trop_vite_pct  trop_vite_sd  passages_avertis_pct  passages_repetes_pct  trop_vite_100km  arret_urgence_s  tour_s  tour_sd  ralent_inutiles_km
S0_aucune_alerte                        1. No NEF       10           73.9          11.5                     0                    68              202          5.4e+03     722     33.8                   0
         B0_full 2. Standard NEF (reactive alert)       10           73.9          11.5                  1.77                    68              202         5.39e+03     722     33.8                   0
       B5_nef_ia              3. NEF + AI (NWDAF)       10           63.2          9.78                  16.3                  68.4              173         4.63e+03     717     33.8               0.146
    B6_herald_ia   4. NEF + AI + HERALD speed law       10           18.9          6.84                  16.1                  66.5             53.1         1.42e+03     778     33.1               0.122
```

## Scénarios SUMO (63) : bench3_rwon_bm1_nbench_herald_rho5
source : `results/berlin/tables/bench3_rwon_bm1_nbench_herald_rho5.csv`

```
          policy                         scenario  graines  trop_vite_pct  trop_vite_sd  passages_avertis_pct  passages_repetes_pct  trop_vite_100km  arret_urgence_s  tour_s  tour_sd  ralent_inutiles_km
S0_aucune_alerte                        1. No NEF       10           73.9          11.5                     0                    68              202          5.4e+03     722     33.8                   0
         B0_full 2. Standard NEF (reactive alert)       10           73.9          11.5                  1.77                    68              202         5.39e+03     722     33.8                   0
       B5_nef_ia              3. NEF + AI (NWDAF)       10           63.2          9.78                  16.3                  68.4              173         4.63e+03     717     33.8               0.146
    B6_herald_ia   4. NEF + AI + HERALD speed law       10             33          6.51                  16.5                  67.2               92         2.46e+03     753     32.8                0.14
```

## Scénarios SUMO (63) : bench3_rwon_bm1_nbench_sp_herald_rho4
source : `results/berlin/tables/bench3_rwon_bm1_nbench_sp_herald_rho4.csv`

```
          policy                         scenario  graines  trop_vite_pct  trop_vite_sd  passages_avertis_pct  passages_repetes_pct  trop_vite_100km  arret_urgence_s  tour_s  tour_sd  ralent_inutiles_km
S0_aucune_alerte                        1. No NEF       10           31.6          33.7                     0                  78.5               49         1.31e+03     617      198                   0
         B0_full 2. Standard NEF (reactive alert)       10           31.6          33.7                  1.42                  78.5               49         1.31e+03     617      198                   0
       B5_nef_ia              3. NEF + AI (NWDAF)       10           33.2          32.1                  19.3                  67.7             45.7         1.22e+03     623      192               0.153
    B6_herald_ia   4. NEF + AI + HERALD speed law       10           8.97          7.16                  29.4                  69.2             36.3              969     779      103               0.143
```

## Scénarios SUMO (63) : bench3_rwon_bm1_nbench_sp_herald_rho5
source : `results/berlin/tables/bench3_rwon_bm1_nbench_sp_herald_rho5.csv`

```
          policy                         scenario  graines  trop_vite_pct  trop_vite_sd  passages_avertis_pct  passages_repetes_pct  trop_vite_100km  arret_urgence_s  tour_s  tour_sd  ralent_inutiles_km
S0_aucune_alerte                        1. No NEF       10           31.6          33.7                     0                  78.5               49         1.31e+03     617      198                   0
         B0_full 2. Standard NEF (reactive alert)       10           31.6          33.7                  1.42                  78.5               49         1.31e+03     617      198                   0
       B5_nef_ia              3. NEF + AI (NWDAF)       10           33.2          32.1                  19.3                  67.7             45.7         1.22e+03     623      192               0.153
    B6_herald_ia   4. NEF + AI + HERALD speed law       10           10.6          7.87                  14.4                  68.7               42         1.12e+03     730      132               0.144
```

## Moniteur (67) : monitor_check_rwon_bm1
source : `results/berlin/tables/monitor_check_rwon_bm1.csv`

```
  case  seed monitor_alarm_by  monitor_alarm_t  breach_at  exposure  hits  hits_after_breach  unsafe_after_breach  unsafe_breach_undetected  mean_lap_s
    H0     1             SPRT              887        NaN         0   355                  0                    0                         0    1.51e+03
    H0     2             SPRT              937        NaN         0   397                  0                    0                         0    1.52e+03
    H0     3             SPRT              300        NaN         0   276                  0                    0                         0    1.52e+03
    H0     4             SPRT         1.44e+03        NaN         0   345                  0                    0                         0    1.51e+03
    H0     5             SPRT              712        NaN         0   409                  0                    0                         0    1.51e+03
H1-off     1              NaN              NaN      3e+03         0   356                272                    0                         0    1.14e+03
H1-off     2              NaN              NaN      3e+03         0   380                278                    0                         0    1.23e+03
H1-off     3              NaN              NaN      3e+03         0   268                197                    0                         0    1.14e+03
H1-off     4              NaN              NaN      3e+03         0   338                267                    0                         0    1.23e+03
H1-off     5              NaN              NaN      3e+03    0.0025   400                313                    1                         1    1.07e+03
 H1-on     1             SPRT              887      3e+03         0   355                293                    0                         0    1.51e+03
 H1-on     2             SPRT              937      3e+03         0   397                308                    0                         0    1.52e+03
 H1-on     3             SPRT              300      3e+03         0   276                222                    0                         0    1.52e+03
 H1-on     4             SPRT         1.44e+03      3e+03         0   345                284                    0                         0    1.51e+03
 H1-on     5             SPRT              712      3e+03         0   409                349                    0                         0    1.51e+03
```

## Moniteur (67) : monitor_check_rwon_bm1_rho0.5
source : `results/berlin/tables/monitor_check_rwon_bm1_rho0.5.csv`

```
  case  seed monitor_alarm_by  monitor_alarm_t  breach_at  exposure  hits  hits_after_breach  unsafe_after_breach  unsafe_breach_undetected  mean_lap_s  sprt_tests  sprt_no_promise  sprt_promise_share  sprt_violation_rate  sprt_eps_mean  cusum_thr_s  cusum_p0  cusum_p1
    H0     1              NaN              NaN        NaN         0   361                  0                    0                         0    1.06e+03           0                7                   0                  NaN            NaN        0.659     0.001     0.999
    H0     2              NaN              NaN        NaN    0.0216   371                  0                    0                         0    1.08e+03           0               38                   0                  NaN            NaN        0.659     0.001     0.999
    H0     3              NaN              NaN        NaN    0.0115   261                  0                    0                         0    1.06e+03           0                3                   0                  NaN            NaN        0.659     0.001     0.999
    H0     4              NaN              NaN        NaN    0.0334   329                  0                    0                         0    1.07e+03           0               11                   0                  NaN            NaN        0.659     0.001     0.999
    H0     5              NaN              NaN        NaN    0.0201   398                  0                    0                         0    1.07e+03           0               17                   0                  NaN            NaN        0.659     0.001     0.999
H1-off     1              NaN              NaN      3e+03         0   361                277                    0                         0    1.06e+03           0                0                 NaN                  NaN            NaN        0.659     0.001     0.999
H1-off     2              NaN              NaN      3e+03     0.027   371                254                   10                        10    1.08e+03           0                0                 NaN                  NaN            NaN        0.659     0.001     0.999
H1-off     3              NaN              NaN      3e+03    0.0113   265                188                    0                         0    1.06e+03           0                0                 NaN                  NaN            NaN        0.659     0.001     0.999
H1-off     4              NaN              NaN      3e+03    0.0183   328                241                    6                         6    1.06e+03           0                0                 NaN                  NaN            NaN        0.659     0.001     0.999
H1-off     5              NaN              NaN      3e+03    0.0226   399                311                    9                         9    1.07e+03           0                0                 NaN                  NaN            NaN        0.659     0.001     0.999
 H1-on     1            CUSUM         3.06e+03      3e+03         0   357                273                    0                         0    1.41e+03           0                7                   0                  NaN            NaN        0.659     0.001     0.999
 H1-on     2            CUSUM         3.06e+03      3e+03         0   409                292                    0                         0    1.41e+03           0               10                   0                  NaN            NaN        0.659     0.001     0.999
 H1-on     3            CUSUM          3.1e+03      3e+03     0.011   272                195                    0                         0    1.41e+03           0                3                   0                  NaN            NaN        0.659     0.001     0.999
 H1-on     4            CUSUM         3.09e+03      3e+03         0   351                264                    0                         0     1.4e+03           0                0                 NaN                  NaN            NaN        0.659     0.001     0.999
 H1-on     5            CUSUM         3.09e+03      3e+03         0   414                326                    0                         0     1.4e+03           0                0                 NaN                  NaN            NaN        0.659     0.001     0.999
```

## Moniteur (67) : monitor_check_rwon_bm1_rho4
source : `results/berlin/tables/monitor_check_rwon_bm1_rho4.csv`

```
  case  seed monitor_alarm_by  monitor_alarm_t  breach_at  exposure  hits  hits_after_breach  unsafe_after_breach  unsafe_breach_undetected  mean_lap_s  sprt_tests  sprt_no_promise  sprt_promise_share  sprt_violation_rate  sprt_eps_mean  cusum_thr_s  cusum_p0  cusum_p1
    H0     1              NaN              NaN        NaN     0.151   377                  0                    0                         0         762           0              120                   0                  NaN            NaN        0.659     0.001     0.999
    H0     2              NaN              NaN        NaN     0.259   386                  0                    0                         0         824           0              182                   0                  NaN            NaN        0.659     0.001     0.999
    H0     3              NaN              NaN        NaN     0.307   251                  0                    0                         0         791           0              123                   0                  NaN            NaN        0.659     0.001     0.999
    H0     4              NaN              NaN        NaN     0.125   311                  0                    0                         0         775           0              147                   0                  NaN            NaN        0.659     0.001     0.999
    H0     5              NaN              NaN        NaN     0.164   397                  0                    0                         0         765           0              120                   0                  NaN            NaN        0.659     0.001     0.999
H1-off     1              NaN              NaN      3e+03     0.167   377                252                   47                        47         766           0                0                 NaN                  NaN            NaN        0.659     0.001     0.999
H1-off     2              NaN              NaN      3e+03     0.261   383                230                   66                        66         826           0                0                 NaN                  NaN            NaN        0.659     0.001     0.999
H1-off     3              NaN              NaN      3e+03     0.262   252                157                   32                        32         789           0                0                 NaN                  NaN            NaN        0.659     0.001     0.999
H1-off     4              NaN              NaN      3e+03     0.138   312                194                   38                        38         776           0                0                 NaN                  NaN            NaN        0.659     0.001     0.999
H1-off     5              NaN              NaN      3e+03     0.165   394                267                   61                        61         764           0                0                 NaN                  NaN            NaN        0.659     0.001     0.999
 H1-on     1            CUSUM         3.05e+03      3e+03     0.046   348                223                    0                         0    1.23e+03           0               27                   0                  NaN            NaN        0.659     0.001     0.999
 H1-on     2            CUSUM         3.08e+03      3e+03    0.0866   404                251                    1                         1    1.29e+03           0               70                   0                  NaN            NaN        0.659     0.001     0.999
 H1-on     3            CUSUM         3.06e+03      3e+03     0.158   272                176                    1                         1     1.3e+03           0               65                   0                  NaN            NaN        0.659     0.001     0.999
 H1-on     4            CUSUM         3.05e+03      3e+03    0.0145   345                227                    0                         0    1.25e+03           0               62                   0                  NaN            NaN        0.659     0.001     0.999
 H1-on     5            CUSUM         3.05e+03      3e+03    0.0102   393                266                    0                         0    1.21e+03           0               33                   0                  NaN            NaN        0.659     0.001     0.999
```

## Moniteur (67) : monitor_check_rwon_bm1_rho5
source : `results/berlin/tables/monitor_check_rwon_bm1_rho5.csv`

```
  case  seed monitor_alarm_by  monitor_alarm_t  breach_at  exposure  hits  hits_after_breach  unsafe_after_breach  unsafe_breach_undetected  mean_lap_s  sprt_tests  sprt_violation_rate  sprt_eps_mean
    H0     1             SPRT              748        NaN    0.0141   354                  0                    0                         0    1.48e+03           7                    1              1
    H0     2            CUSUM              438        NaN   0.00743   404                  0                    0                         0     1.5e+03           3                    1              1
    H0     3             SPRT              664        NaN    0.0291   275                  0                    0                         0     1.5e+03          14                0.929              1
    H0     4             SPRT              421        NaN    0.0143   350                  0                    0                         0     1.5e+03           7                    1              1
    H0     5             SPRT              743        NaN    0.0122   409                  0                    0                         0    1.48e+03           7                    1              1
H1-off     1              NaN              NaN      3e+03     0.276   380                254                   66                        66         767           0                  NaN            NaN
H1-off     2              NaN              NaN      3e+03     0.349   395                235                   91                        91         790           0                  NaN            NaN
H1-off     3              NaN              NaN      3e+03     0.514   255                152                   71                        71         758           0                  NaN            NaN
H1-off     4              NaN              NaN      3e+03     0.343   309                187                   67                        67         745           0                  NaN            NaN
H1-off     5              NaN              NaN      3e+03     0.254   390                260                   78                        78         729           0                  NaN            NaN
 H1-on     1             SPRT              748      3e+03    0.0141   354                283                    0                         0    1.48e+03           7                    1              1
 H1-on     2            CUSUM              438      3e+03   0.00743   404                312                    0                         0     1.5e+03           3                    1              1
 H1-on     3             SPRT              664      3e+03    0.0291   275                210                    0                         0     1.5e+03          14                0.929              1
 H1-on     4             SPRT              421      3e+03    0.0143   350                284                    0                         0     1.5e+03           7                    1              1
 H1-on     5             SPRT              743      3e+03    0.0122   409                342                    0                         0    1.48e+03           7                    1              1
```

## Banc : préavis du rejeu (14) : bench_replay_notice
source : `results/berlin/tables/bench_replay_notice.csv`

```
          source  param  n  warned  median    p05  positive
           guard    0.6 55   0.309  -0.191 -0.253    0.0182
           guard    0.8 55   0.273  -0.227 -0.329    0.0182
predictive_bench    0.7 55   0.545  -0.156  -7.82     0.218
  reactive_bench      1 55   0.236  -0.244  -4.43    0.0182
```

## Banc : préavis par cause (14) : bench_replay_notice_by_cause
source : `results/berlin/tables/bench_replay_notice_by_cause.csv`

```
          source  param cause  n  warned  median  positive
           guard    0.6   rtt 23   0.739  -0.191    0.0435
           guard    0.6    ul 32       0     NaN         0
           guard    0.8   rtt 23   0.652  -0.227    0.0435
           guard    0.8    ul 32       0     NaN         0
predictive_bench    0.7   rtt 23   0.478   -0.16     0.174
predictive_bench    0.7    ul 32   0.594   -0.15      0.25
  reactive_bench      1   rtt 23   0.565  -0.244    0.0435
  reactive_bench      1    ul 32       0     NaN         0
```

## Banc : mise en place des abonnements (14) : subscription_setup
source : `results/berlin/tables/subscription_setup.csv`

```
 n  median_ms  p95_ms  max_ms
10       12.7    19.4    20.6
```

## Banc : alerte native (14) : native_check
source : `results/berlin/tables/native_check.csv`

```
                                 test  essais  avec_notification_native
perte GTP-U 100 % (épisodes « loss »)     120                         0
       UE arrêté (12_native_check.sh)       3                         0
```

## Choix du modèle (22) : model_selection
source : `results/berlin/tables/model_selection.csv`

```
   model  pr_auc  roc_auc  theta_at_budget  recall_at_budget  lead_median_s  fa_per_km  fit_s  infer_ms  val_events  selected  pr_auc_test  recall_test  lead_median_test_s  fa_per_km_test
lightgbm   0.792    0.952              0.7             0.286              9      0.356   7.33      2.38          56      True        0.471        0.127                   7           0.268
catboost   0.826    0.963             0.85             0.268              9      0.214   3.73      3.76          56     False        0.513       0.0545                   5           0.107
     hgb    0.81    0.957              0.8             0.268              9      0.285   4.48      33.6          56     False        0.487       0.0727                   6           0.214
 xgboost    0.82    0.961             0.65              0.25            8.5      0.427    125      24.2          56     False        0.476        0.109                 7.5           0.161
     gbm   0.815    0.955             0.85             0.196              8      0.285   15.9      2.17          56     False        0.442       0.0727                   8           0.161
```

## DoNext H-Bahn (25)
source : `data/donext/raw/donext_summary.json`

```
{
 "subset": "H-Bahn",
 "ping_step_s": 7.0,
 "rtt_hold_s": 5.0,
 "route_m": 991.4842669829476,
 "share_5g": 0.9668653681293486,
 "files": {
  "data/donext/raw/donext_HBahn_C.csv": {
   "passages": 869,
   "points": 121530,
   "rtt_filled_pct": 41.3,
   "ul_filled_pct": 1.4,
   "rtt_ge_req_pct": 0.66,
   "ul_le_req_pct": 4.59,
   "events": 75,
   "events_rtt": 66,
   "events_ul": 9,
   "runs_with_event": 63,
   "ping_gaps_15s": 2846,
   "ping_gap_s": 50087
  }
 }
}
```

Détection de la 5G NSA (sortie de `25_donext.py convert`, non enregistrée dans un fichier) : sur les secondes étiquetées par la colonne network, SS-RSRP présent 97 % du temps quand l'étiquette dit 5G, 0 % quand elle dit 4G (14 410 secondes).

