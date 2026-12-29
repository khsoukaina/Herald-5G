# Détecteur du moniteur QoS HERALD (gawk). Entrée : sortie de « ping -D -O -n -i I <UE> ».
# Variables : interval_ms, k (sondes consécutives), fracs ("1.0 0.8 0.6"), req_ms, probe_file.
# Sorties :
#   probe_file : « R <envoi_ns> <seq> <rtt_ms> » pour chaque réponse, « N <envoi_estimé_ns> <seq> » pour
#                chaque sonde encore sans réponse au départ de la suivante (perte ou retard) ;
#   stdout     : « D <détection_ns> <fraction> <seuil_ms> » quand k sondes consécutives dépassent le seuil.
# Une sonde est jugée « au-dessus du seuil » dès que son retard dépasse le seuil, sans attendre sa réponse :
# c'est ce qu'un moniteur temps réel peut savoir à cet instant (précision : un intervalle de sondage).

function unwrap(s,    u) {               # icmp_seq tourne sur 16 bits
  u = off + s
  if (hi > 0 && u < hi - 32768) { off += 65536; u += 65536 }
  else if (off >= 65536 && u > hi + 32768) { u -= 65536 }
  if (u > hi) hi = u
  return u
}
function ns(t) { return sprintf("%.0f", t * 1e9) }
function evaluate(now,    j, s, b, td, lo) {
  for (j = 1; j <= nf; j++) {
    while (ptr[j] <= hi) {
      s = ptr[j]
      if (s in rtt)                                { b = (rtt[s] > thr[j]); td = recv[s] }
      else if ((s in snd) && now - snd[s] > thr[j]) { b = 1; td = now }
      else if (!(s in snd) && hi - s > 50)          { b = 1; td = now }   # sonde jamais signalée : perdue
      else break
      if (b) {
        bad[j]++; good[j] = 0
        if (armed[j] && bad[j] >= K) { print "D", ns(td), F[j], thr[j] * 1000; fflush(); armed[j] = 0 }
      } else {
        good[j]++; bad[j] = 0
        if (!armed[j] && good[j] >= K) armed[j] = 1      # réarmement après k sondes bonnes
      }
      ptr[j]++
    }
  }
  lo = ptr[1]; for (j = 2; j <= nf; j++) if (ptr[j] < lo) lo = ptr[j]
  while (clean < lo - 2000) { delete rtt[clean]; delete recv[clean]; delete snd[clean]; clean++ }
}
BEGIN {
  I = interval_ms / 1000.0; K = k + 0
  nf = split(fracs, F, " ")
  for (j = 1; j <= nf; j++) { thr[j] = F[j] * req_ms / 1000.0; armed[j] = 1; bad[j] = 0; good[j] = 0; ptr[j] = 1 }
  hi = 0; off = 0; clean = 1
}
/bytes from/ && !/DUP!/ {
  ts = substr($1, 2, length($1) - 2) + 0
  s = ""; r = ""
  for (i = 2; i <= NF; i++) {
    if ($i ~ /^icmp_seq=/) s = substr($i, 10) + 0
    else if ($i ~ /^time=/) r = substr($i, 6) + 0
  }
  if (s == "" || r == "") next
  u = unwrap(s)
  rtt[u] = r / 1000.0; recv[u] = ts; snd[u] = ts - r / 1000.0
  printf "R %s %d %.3f\n", ns(snd[u]), u, r >> probe_file; fflush(probe_file)
  evaluate(ts); next
}
/no answer yet/ {
  ts = substr($1, 2, length($1) - 2) + 0
  if (!match($0, /icmp_seq=[0-9]+/)) next
  u = unwrap(substr($0, RSTART + 9, RLENGTH - 9) + 0)
  if (!(u in snd)) snd[u] = ts - I
  printf "N %s %d\n", ns(snd[u]), u >> probe_file; fflush(probe_file)
  evaluate(ts); next
}
