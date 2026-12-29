| Element | 3GPP | HERALD testbed | Status |
|---|---|---|---|
| NWDAF discovery | Nnrf_NFManagement (TS 29.510) | NF registration in the free5GC NRF | as specified |
| Analytics subscription | Nnwdaf_EventsSubscription, QOS_SUSTAINABILITY (TS 29.520) | same service and event, subset of parameters | subset |
| Analytics target | area or path of interest, any UE (TS 23.288 §6.9) | one UE (the shuttle) | deviation |
| Data collection | OAM, NG-RAN, UPF via DCCF (TS 23.288 §6.2) | radio KPIs of the trace, pushed every second | deviation |
| Exposure to the AF | AnalyticsExposure API (TS 29.522) | Monitoring Event channel of the real NEF (TS 29.122); AnalyticsExposure is absent from free5GC | stand-in |
| Analytics output | QosSustainabilityInfo: startTs, endTs, threshold, confidence (TS 29.520) | same fields on the Nnwdaf path; the alert itself is carried by the NEF path | subset |
| Model | MTLF / AnLF split (TS 23.288, Rel. 17) | one process, model trained offline | simplified |
